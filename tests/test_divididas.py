import os
import sys
import unittest
from unittest import mock

import requests

import test_skus          # define as variáveis EXP_* de teste
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import app as app_mod
import divididas
import fontes


def oi(mlb, q, preco, fee, sku='S1'):
    return {'item': {'id': mlb, 'title': 'T ' + mlb, 'seller_sku': sku}, 'quantity': q, 'unit_price': preco, 'sale_fee': fee}


class FakeML:
    """ML simulado: carrinho 5000 com o pedido antigo cancelado (1) e dois pedidos novos (11 e 12), cada um num envio."""
    def __init__(self):
        self.pedidos = {
            '1': {'id': 1, 'status': 'cancelled', 'pack_id': 5000, 'shipping': {}, 'buyer': {'id': 777}},
            '11': {'id': 11, 'status': 'paid', 'pack_id': 5000, 'date_created': '2026-12-01T10:00:00.000-03:00', 'shipping': {'id': 9002}, 'buyer': {'id': 777}, 'order_items': [oi('MLB1000001', 1, 100.0, 12.0, 'CADEIRA')]},
            '12': {'id': 12, 'status': 'paid', 'pack_id': 5000, 'date_created': '2026-12-01T10:00:00.000-03:00', 'shipping': {'id': 9001}, 'buyer': {'id': 777}, 'order_items': [oi('MLB1000002', 2, 50.0, 6.0, 'MESA')]},
        }
        self.packs = {'5000': {'id': 5000, 'buyer': {'id': 777}, 'orders': [{'id': 1}, {'id': 11}, {'id': 12}]}}
        self.msgs, self.caps, self.posts = [], 1, []
        self.recusa = None

    def ml(self, tk, caminho, params=None):
        p = caminho.strip('/').split('/')
        if caminho == '/orders/search':
            return {'results': [self.pedidos['11'], self.pedidos['12']], 'paging': {'total': 2}}
        if p[0] == 'orders':
            return self.pedidos[p[1]]
        if p[0] == 'packs':
            if p[1] not in self.packs:
                raise RuntimeError('404 Client Error')
            return self.packs[p[1]]
        if p[0] == 'shipments' and len(p) == 2:
            return {'status': 'ready_to_ship', 'substatus': 'ready_to_print', 'logistic_type': 'xd_drop_off'}
        if p[0] == 'shipments' and p[2] == 'costs':
            return {'senders': [{'user_id': 99, 'cost': 20.0}]}
        if caminho == '/items':
            return []
        if caminho.startswith('/messages/packs/'):
            assert params['mark_as_read'] == 'false'
            return {'messages': list(self.msgs), 'conversation_status': {'status': 'active'}}
        if caminho.endswith('/caps_available'):
            return [{'option_id': 'OTHER', 'cap_available': self.caps}, {'option_id': 'SEND_INVOICE_LINK', 'cap_available': 1}]
        raise RuntimeError('rota inesperada ' + caminho)

    def post(self, url, params=None, json=None, **kw):
        self.posts.append((url, params, json))
        if self.recusa:
            return mock.Mock(ok=False, status_code=self.recusa, json=lambda: {'message': 'The conversation is blocked'}, text='')
        self.msgs.append({'from': {'user_id': '99'}, 'text': json['text'], 'message_date': {'created': '2026-12-03T11:00:00.000-03:00'}})
        return mock.Mock(ok=True, status_code=201, json=lambda: {'status': 'available'})


class Base(unittest.TestCase):
    def setUp(self):
        self.f = FakeML()
        divididas._RECENTES.clear()
        self.p = [mock.patch.object(fontes, 'token', lambda c: 't'), mock.patch.object(fontes, '_vendedor', lambda c, t: '99'), mock.patch.object(fontes, '_ml', self.f.ml),
                  mock.patch.object(fontes._SESS, 'post', self.f.post)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()


class TestDeteccao(Base):
    def test_venda_dividida_em_dois_envios(self):
        itens = fontes.pedidos_financeiros('ML19', '2026-12-01', '2026-12-01', somente_a_enviar=True)['itens']
        por = {i['pedido']: i for i in itens}
        self.assertEqual((por['12']['pacotes'], por['12']['pacote_num']), (2, 1))           # envios em ordem: 9001 = pacote 1
        self.assertEqual((por['11']['pacotes'], por['11']['pacote_num']), (2, 2))
        self.assertEqual(por['11']['envios_venda'], '9001,9002')
        self.assertEqual(por['11']['frete'], 20.0)                                          # cada envio é só de um pedido: o frete NÃO é dividido
        self.assertIn('dividida pelo ML em 2 pacotes', por['11']['obs'])

    def test_carrinho_num_envio_so_nao_e_dividido(self):
        self.f.pedidos['11']['shipping'] = {'id': 9001}
        itens = fontes.pedidos_financeiros('ML19', '2026-12-01', '2026-12-01', somente_a_enviar=True)['itens']
        self.assertEqual({i['pacotes'] for i in itens}, {1})
        self.assertEqual({i['frete'] for i in itens}, {10.0})                               # mesmo envio para os 2 pedidos: divide

    def test_falha_ao_ler_pedido_do_carrinho_usa_regra_antiga(self):
        orig = self.f.ml
        def ml(tk, caminho, params=None):
            if caminho == '/orders/12':
                raise RuntimeError('HTTP 500')
            return orig(tk, caminho, params)
        with mock.patch.object(fontes, '_ml', ml):
            info = fontes.info_pack('t', 5000)
        self.assertFalse(info['completo'])

    def test_calcular_repassa_os_campos_do_pacote(self):
        app_mod.app.config['TESTING'] = True
        c = app_mod.app.test_client()
        c.post('/login', data={'usuario': 'admin', 'senha': 'senha-de-teste'})
        lin = {'conta': 'ML19', 'pedido': '11', 'mlb': 'MLB1', 'sku': 'A', 'titulo': 'P', 'grupo': 'a_enviar', 'quantidade': 1, 'venda': 100, 'tarifa': 10, 'frete': 10,
               'pack_id': '5000', 'envio_id': '9002', 'pacotes': 2, 'pacote_num': 2, 'envios_venda': '9001,9002'}
        l = c.post('/api/vendas/calcular', json={'linhas': [lin], 'cadastro': {}, 'parametros': {'imposto_pct': 8}}).get_json()['linhas'][0]
        self.assertEqual((l['pacotes'], l['pacote_num'], l['envios_venda']), ('2', '2', '9001,9002'))


class TestAviso(Base):
    def test_texto_cabe_no_limite_do_ml(self):
        for n in (2, 9, 25):
            t = divididas.texto_aviso(n)
            self.assertLessEqual(len(t), 350); t.encode('latin-1')
            self.assertIn('%d pacotes' % n, t); self.assertIn(divididas.MARCA, t)

    def test_estado(self):
        self.assertEqual(divididas.estado('ML19', 't', '99', '5000')['estado'], 'pode')
        self.f.caps = 0
        self.assertEqual(divididas.estado('ML19', 't', '99', '5000')['estado'], 'bloqueado')
        self.f.msgs.append({'from': {'user_id': '99'}, 'text': divididas.texto_aviso(2), 'message_date': {'created': '2026-12-02T09:00:00.000-03:00'}})
        e = divididas.estado('ML19', 't', '99', '5000')
        self.assertEqual((e['estado'], e['data']), ('enviado', '02/12/2026'))

    def test_avisar_uma_vez_pelo_motivo_other(self):
        r = divididas.avisar('ML19', 't', '99', '5000')
        self.assertEqual(r['status'], 'OK')
        url, params, corpo = self.f.posts[0]
        self.assertTrue(url.endswith('/messages/action_guide/packs/5000/option')); self.assertEqual(params, {'tag': 'post_sale'})
        self.assertEqual(corpo, {'option_id': 'OTHER', 'text': divididas.texto_aviso(2)})
        divididas._RECENTES.clear()
        r2 = divididas.avisar('ML19', 't', '99', '5000')                                     # a conversa já tem o aviso: nunca manda de novo
        self.assertEqual(r2['status'], 'PULADO'); self.assertEqual(len(self.f.posts), 1)

    def test_conversa_aberta_vai_pela_conversa(self):
        self.f.msgs.append({'from': {'user_id': '777'}, 'text': 'cadê o resto?'})
        r = divididas.avisar('ML19', 't', '99', '5000')
        self.assertEqual(r['status'], 'OK')
        url, _, corpo = self.f.posts[0]
        self.assertTrue(url.endswith('/messages/packs/5000/sellers/99'))
        self.assertEqual((corpo['from'], corpo['to']), ({'user_id': '99'}, {'user_id': '777'}))

    def test_venda_que_nao_esta_mais_dividida_nao_recebe(self):
        self.f.pedidos['11']['shipping'] = {'id': 9001}
        r = divididas.avisar('ML19', 't', '99', '5000')
        self.assertEqual(r['status'], 'PULADO'); self.assertFalse(self.f.posts)

    def test_recusa_do_ml_libera_e_nao_marca(self):
        self.f.recusa = 403
        r = divididas.avisar('ML19', 't', '99', '5000')
        self.assertEqual(r['status'], 'ERRO'); self.assertIn('403', r['mensagem'])
        self.f.recusa = None
        self.assertEqual(divididas.avisar('ML19', 't', '99', '5000')['status'], 'OK')

    def test_queda_de_conexao_nao_repete(self):
        def cai(*a, **kw):
            raise requests.ConnectionError('caiu')
        with mock.patch.object(fontes._SESS, 'post', cai):
            r = divididas.avisar('ML19', 't', '99', '5000')
        self.assertEqual(r['status'], 'NAO_CONFIRMADO')
        self.assertEqual(divididas.avisar('ML19', 't', '99', '5000')['status'], 'PULADO')      # anti clique duplo segura por 10 minutos


class TestRotas(Base):
    def setUp(self):
        super().setUp()
        app_mod.app.config['TESTING'] = True
        self.c = app_mod.app.test_client()
        self.c.post('/login', data={'usuario': 'admin', 'senha': 'senha-de-teste'})

    def test_estado_e_somente_leitura(self):
        d = self.c.post('/api/vendas/divididas-estado', json={'vendas': [{'conta': 'ML19', 'pack': '5000'}]}).get_json()
        self.assertTrue(d['somente_leitura']); self.assertEqual(d['estados'][0]['estado'], 'pode'); self.assertFalse(self.f.posts)

    def test_avisar_exige_confirmacao(self):
        r = self.c.post('/api/vendas/divididas-avisar', json={'vendas': [{'conta': 'ML19', 'pack': '5000'}]})
        self.assertEqual(r.status_code, 400); self.assertFalse(self.f.posts)
        d = self.c.post('/api/vendas/divididas-avisar', json={'confirmacao': 'AVISAR_PACOTES', 'vendas': [{'conta': 'ML19', 'pack': '5000'}]}).get_json()
        self.assertEqual(d['enviados'], 1)

    def test_automatico_so_com_a_variavel(self):
        corpo = {'confirmacao': 'AVISAR_PACOTES', 'automatico': True, 'vendas': [{'conta': 'ML19', 'pack': '5000'}]}
        with mock.patch.dict(os.environ, {'EXP_AVISO_PACOTES_AUTO': ''}):
            self.assertEqual(self.c.post('/api/vendas/divididas-avisar', json=corpo).status_code, 400)
        with mock.patch.dict(os.environ, {'EXP_AVISO_PACOTES_AUTO': '1'}):
            self.assertEqual(self.c.post('/api/vendas/divididas-avisar', json=corpo).get_json()['enviados'], 1)

    def test_valida_entrada(self):
        for v in ([], [{'conta': 'SHOPEE', 'pack': '5000'}], [{'conta': 'ML19', 'pack': 'abc'}], [{'conta': 'ML19', 'pack': str(i + 100000)} for i in range(11)]):
            self.assertEqual(self.c.post('/api/vendas/divididas-estado', json={'vendas': v}).status_code, 400)

    def test_tela_traz_o_modelo_da_mensagem(self):
        html = self.c.get('/vendas').get_data(as_text=True)
        self.assertIn('id="vDivCaixa"', html); self.assertIn('AVISAR_PACOTES', html); self.assertIn('dividiu a sua compra em {n} pacotes', html.replace('&#34;', '"'))


if __name__ == '__main__':
    unittest.main()


class TestRaioX(unittest.TestCase):
    def test_raio_x_tira_dados_pessoais_e_segue_o_envio(self):
        def ml(tk, caminho, params=None):
            if caminho == '/orders/2000019286041242':
                return {'id': 2000019286041242, 'status': 'cancelled', 'pack_id': None, 'shipping': {'id': 111}, 'buyer': {'id': 5, 'nickname': 'FULANO', 'first_name': 'Ana'}}
            if caminho == '/shipments/111':
                return {'id': 111, 'order_id': 2000019286041242, 'status': 'delivered', 'receiver_address': {'street_name': 'Rua X'}}
            if caminho == '/shipments/222':
                return {'id': 222, 'order_id': 999, 'status': 'delivered'}
            if caminho == '/orders/999':
                return {'id': 999, 'status': 'paid'}
            raise RuntimeError('HTTP 404')
        with mock.patch.object(fontes, 'token', lambda c: 't'), mock.patch.object(fontes, '_ml', ml):
            r = fontes.raio_x('ML19', '2000019286041242', '222')
        q = r['consultas']
        self.assertEqual(q['/orders/2000019286041242']['dados']['buyer'], {'id': 5})
        self.assertNotIn('receiver_address', q['/shipments/111']['dados'])
        self.assertTrue(q['/orders/999']['ok']); self.assertFalse(q['/packs/2000019286041242']['ok'])
