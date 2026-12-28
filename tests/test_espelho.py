import copy
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('EXP_SECRET_KEY', 'teste')
os.environ.setdefault('EXP_LOGIN_USER', 'admin')

import app
import espelho
import fontes


class TestEspelho(unittest.TestCase):
    def setUp(self):
        espelho.limpar()
        self.lidos, self.falha = [], None
        self.pedidos = {i: self.ped(i) for i in range(1, 5)}
        self.envios = {1: ('ready_to_ship', 'invoice_pending', '2026-12-20'), 2: ('ready_to_ship', 'printed', '2099-01-01'), 3: ('shipped', '', ''), 4: ('pending', 'buffered', '')}
        for alvo, novo in ((fontes, {'token': lambda c: 't', '_vendedor': lambda c, t: '99', '_ml': self.ml}), (espelho, {'_comecar': espelho._rodar})):      # nos testes a leitura roda na hora
            for nome, f in novo.items():
                p = mock.patch.object(alvo, nome, f); p.start(); self.addCleanup(p.stop)
        self.addCleanup(espelho.limpar)

    def ped(self, i, **kw):
        return dict({'id': i, 'status': 'paid', 'date_created': '2026-12-19T09:00:00.000-03:00', 'shipping': {'id': i}, 'order_items': [
            {'item': {'id': 'MLB100000%d' % i, 'title': 'T', 'seller_sku': 'S%d' % i}, 'quantity': 1, 'unit_price': 50.0, 'sale_fee': 8.0}]}, **kw)

    def ml(self, tk, caminho, params=None):
        self.lidos.append(caminho)
        if self.falha and caminho.startswith(self.falha):
            raise RuntimeError('HTTP 500')
        if caminho == '/orders/search':
            todos, o = list(self.pedidos.values()), params['offset']
            return {'results': copy.deepcopy(todos[o:o + params['limit']]), 'paging': {'total': len(todos)}}
        p = caminho.split('/')
        if p[1] == 'packs':
            return {'orders': [{'id': i} for i, x in self.pedidos.items() if str(x.get('pack_id')) == p[2]]}
        if p[1] == 'orders':
            return self.pedidos[int(p[2])]
        if p[1] == 'items':
            return {'id': p[2], 'price': 50} if len(p) > 2 else [{'code': 200, 'body': {'id': m, 'price': 50}} for m in params['ids'].split(',')]
        st, sub, lim = self.envios[int(p[2])]
        if caminho.endswith('/lead_time'):
            return {'estimated_handling_limit': {'date': lim + 'T00:00:00.000-03:00'}} if lim else {}
        if caminho.endswith('/costs'):
            return {'senders': [{'user_id': 99, 'cost': 10.0}]}
        return {'status': st, 'substatus': sub, 'logistic_type': 'xd_drop_off'}

    def ler(self, **kw):
        espelho.situacao(['ML19'])
        return [r['pedido'] for r in espelho.linhas(['ML19'], **kw)]

    def envelhecer(self, s=400):
        e = espelho._CONTAS['ML19']
        e['quando'] -= s; e['tentou'] -= s
        self.lidos.clear()

    def test_listas_iguais_as_da_busca_direta(self):
        for kw in ({}, {'atraso_antes': '2026-12-28'}, {'vence_ate': '2026-12-28'}, {'vence_apos': '2026-12-28'}, {'etapa': 'nf'}, {'etapa': 'impressa'}):
            direto = fontes.pedidos_financeiros('ML19', '2026-12-01', '2026-12-28', somente_a_enviar=True, **kw)['itens']
            espelho.situacao(['ML19'])
            self.assertEqual(espelho.linhas(['ML19'], **kw), direto, kw)

    def test_segunda_leitura_so_rele_o_que_ainda_nao_saiu(self):
        self.assertEqual(self.ler(), ['1', '2', '4'])
        self.lidos.clear()
        self.assertEqual(self.ler(), ['1', '2', '4']); self.assertEqual(self.lidos, [])                     # cópia nova: nada é lido
        self.envelhecer(); self.ler()
        self.assertEqual(sorted(self.lidos), ['/orders/search', '/shipments/1', '/shipments/2', '/shipments/4'])          # frete, prazo e preço ficam lembrados
        self.assertNotIn('/shipments/3', self.lidos)

    def test_venda_nova_despachada_e_cancelada(self):
        self.ler(); v1 = espelho.situacao(['ML19'])['ML19']['versao']
        self.envelhecer(); self.ler()
        self.assertEqual(espelho.situacao(['ML19'])['ML19']['versao'], v1)                                     # nada mudou: a versão é a mesma
        self.envelhecer(); del self.pedidos[2]; self.envios[1] = ('shipped', '', ''); self.pedidos[5] = self.ped(5); self.envios[5] = ('ready_to_ship', 'invoice_pending', '')
        self.assertEqual(self.ler(), ['4', '5'])
        self.assertNotEqual(espelho.situacao(['ML19'])['ML19']['versao'], v1)

    def test_prazo_relido_quando_a_etiqueta_e_liberada(self):
        self.ler(); self.envelhecer(); self.envios[4] = ('ready_to_ship', 'ready_to_print', '2026-12-26')
        self.assertIn('4', self.ler(atraso_antes='2026-12-28'))

    def test_falha_mantem_a_copia_e_avisa_mas_nao_para_sempre(self):
        self.ler(); self.envelhecer(); self.falha = '/orders/search'
        self.assertEqual(self.ler(), ['1', '2', '4'])
        s = espelho.situacao(['ML19'])['ML19']
        self.assertTrue(s['pronto']); self.assertIn('Não consegui', s['erro'])
        self.envelhecer(espelho.VENCE_S)
        self.assertFalse(espelho.situacao(['ML19'])['ML19']['pronto'])                                        # velha demais: não mostra como se fosse de agora

    def test_envio_sem_resposta_fica_com_a_ultima_leitura(self):
        self.ler(); self.envelhecer(); self.falha = '/shipments/1'
        self.assertEqual(self.ler(), ['1', '2', '4'])
        self.assertEqual(espelho.linhas(['ML19'])[0]['substatus'], 'invoice_pending')
        self.assertNotIn('1', espelho._CONTAS['ML19']['despachados'])

    def test_carrinho_separado_em_pacotes_depois_da_primeira_leitura(self):
        self.pedidos = {i: self.ped(i, pack_id=77, shipping={'id': 1}) for i in (1, 2)}
        self.ler(); self.assertEqual({r['pacotes'] for r in espelho.linhas(['ML19'])}, {1})
        self.envelhecer(); self.ler(); self.assertNotIn('/packs/77', self.lidos)
        self.envelhecer(); self.pedidos[2]['shipping'] = {'id': 2}
        self.ler(); self.assertEqual({r['pacotes'] for r in espelho.linhas(['ML19'])}, {2})

    def test_muitas_paginas_e_pedido_que_escapou(self):
        self.pedidos = {i: self.ped(i, shipping={'id': 1}) for i in range(1, 131)}
        original, perdeu = self.ml, []
        def ml(tk, caminho, params=None):
            r = original(tk, caminho, params)
            if caminho == '/orders/search' and params['offset'] == 50 and not perdeu:
                perdeu.append(1); r['results'].pop(0)                                                      # um cancelamento empurrou a lista
            return r
        with mock.patch.object(fontes, '_ml', ml):
            self.assertEqual(len(self.ler()), 130)

    def test_rota(self):
        c = app.app.test_client()
        self.assertIn(c.post('/api/vendas/espelho', json={'contas': ['ML19']}).status_code, (401, 503))
        with mock.patch.object(app, '_configurado', lambda: True):
            with c.session_transaction() as s:
                s['ok'] = True
            corpo = {'contas': ['ML19'], 'prazo': 'atrasadas', 'etapa': 'todos'}
            c.post('/api/vendas/espelho', json=corpo)
            d = c.post('/api/vendas/espelho', json=corpo).get_json()
            self.assertTrue(d['pronto']); self.assertEqual([r['pedido'] for r in d['itens']], ['1'])
            igual = c.post('/api/vendas/espelho', json=dict(corpo, versao=d['versao'])).get_json()
            self.assertTrue(igual['igual']); self.assertNotIn('itens', igual)
            for ruim in ({'contas': ['SHOPEE']}, {'contas': []}, {'contas': ['ML19'], 'prazo': 'x'}, {'contas': ['ML19'], 'etapa': 'x'}):
                self.assertEqual(c.post('/api/vendas/espelho', json=ruim).status_code, 400)

    def test_preco_alterado_e_relido(self):
        self.ler(); espelho.esquecer_preco('ML19', 'MLB1000001'); self.envelhecer(); self.ler()
        self.assertEqual([x for x in self.lidos if x.startswith('/items')], ['/items'])


if __name__ == '__main__':
    unittest.main()
