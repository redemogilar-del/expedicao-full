"""Expedição ML: ML simulado; banco SQLite de verdade (ou o PostgreSQL de EXP_TESTE_PG, que é o que roda no Render)."""
import io
import os
import tempfile
import threading
import unittest
import zipfile
from unittest import mock

import requests

import test_skus          # define as variáveis EXP_* de teste
import app as app_mod
import banco
import expedicao
import fontes
import registro

VEND = {'ML19': '19', 'ML44': '44'}


class Resp:
    def __init__(self, status=200, corpo=None, content=b''):
        self.status_code, self._c, self.content = status, corpo, content

    def json(self):
        if self._c is None:
            raise ValueError('sem json')
        return self._c


class FakeML:
    def __init__(self):
        self.envios, self.pedidos, self.notas, self.posts, self.baixadas = {}, {}, {}, [], []
        self.fora, self.nota_modo, self.etiqueta_erro, self.corpo_etiqueta = set(), 'ok', None, None

    def venda(self, envio, conta='ML19', sub='ready_to_print', status='ready_to_ship', pedidos=None, pack=None, log='cross_docking'):
        pedidos = pedidos or {'20000%s' % envio: 'paid'}
        self.envios[envio] = {'dono': VEND[conta], 'corpo': {'id': int(envio), 'status': status, 'substatus': sub, 'logistic_type': log}, 'pedidos': list(pedidos)}
        for p, st in pedidos.items():
            self.pedidos[p] = {'id': int(p), 'status': st, 'pack_id': pack, 'seller': {'id': int(VEND[conta])}, 'shipping': {'id': int(envio)},
                               'order_items': [{'quantity': 2, 'item': {'seller_sku': 'VP50_' + p[-3:], 'title': 'Manta'}}]}

    def get(self, url, params=None, headers=None, timeout=None, **kw):
        c, dono = url.replace(fontes.API, ''), headers['Authorization'][-2:]
        if c in self.fora:
            return Resp(500)
        if c == '/shipment_labels':
            if self.etiqueta_erro:
                return self.etiqueta_erro
            ids = params['shipment_ids'].split(',')
            self.baixadas.append(ids)
            return Resp(content=self.corpo_etiqueta or b'%PDF-1.4 ' + ','.join(ids).encode())
        p = c.strip('/').split('/')
        if p[0] == 'shipments':
            e = self.envios.get(p[1])
            if not e or e['dono'] != dono:
                return Resp(404)
            return Resp(corpo=[{'order_id': int(o)} for o in e['pedidos']] if p[-1] == 'items' else e['corpo'])
        if p[0] == 'orders':
            return Resp(corpo=self.pedidos[p[1]]) if p[1] in self.pedidos else Resp(404)
        if p[0] == 'users' and p[2] == 'invoices':
            return Resp(corpo=self.notas[p[4]]) if p[4] in self.notas else Resp(404)
        raise AssertionError('rota inesperada ' + c)

    def post(self, url, json=None, **kw):
        self.posts.append((url, json))
        if self.nota_modo == 'queda':
            raise requests.ConnectionError('caiu')
        if self.nota_modo == 'recusa':
            return Resp(400, {'message': 'CPF do destinatário inválido', 'error_code': '14'})
        for o in json['orders']:
            self.notas[str(o)] = {'status': 'authorized', 'invoice_number': 777}
        return Resp(corpo={'status': 'authorized', 'invoice_number': 777})


class Base(unittest.TestCase):
    def setUp(self):
        self.ml = FakeML()
        pg = os.getenv('EXP_TESTE_PG')
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        url = pg or 'sqlite:///' + os.path.join(self.dir.name, 't.db')
        self.geradas = mock.Mock(return_value={})
        self.anota = mock.Mock(return_value={'gravados': 1})
        for p in (mock.patch.dict(os.environ, {'EXP_BANCO_URL': url}), mock.patch.object(fontes, '_SESS', self.ml), mock.patch.object(fontes, 'token', lambda c: 'tk-' + c[-2:]),
                  mock.patch.object(fontes, '_vendedor', lambda c, tk: VEND[c]), mock.patch.object(fontes, 'etiquetas_geradas_consultar', self.geradas), mock.patch.object(fontes, 'etiquetas_geradas_registrar', self.anota)):
            p.start()
            self.addCleanup(p.stop)
        with banco.transacao() as t:
            t.sql('DELETE FROM exp_envios')
            t.sql('DELETE FROM exp_historico')
        self.c = app_mod.app.test_client()
        with self.c.session_transaction() as s:
            s['ok'] = True

    def post(self, rota, espera=200, **corpo):
        r = self.c.post('/api/expedicao/' + rota, json=corpo)
        self.assertEqual(r.status_code, espera, r.get_data(as_text=True)[:300])
        return r.get_json()

    def imprimir(self, *envios, conta='ML19', **kw):
        return self.post('imprimir', quem='Ana', formato=kw.pop('formato', 'pdf'), envios=[{'conta': conta, 'envio': e} for e in envios], **kw)

    def nota(self, *envios):
        return self.post('nota', confirmacao='EMITIR_NOTA', quem='Ana', envios=[{'conta': 'ML19', 'envio': e} for e in envios])['resultados']

    def bipar(self, codigo, modo='embalar', quem='Beto'):
        return self.post('bipar', codigo=codigo, modo=modo, quem=quem)

    def acoes(self):
        return [h['acao'] for h in registro.historico('2000-01-01', '2999-12-31')]

    @staticmethod
    def sit(d):
        return {r['envio']: r['status'] for r in d['resultados']}


class TestImprimir(Base):
    def test_imprime_uma_vez_so(self):
        self.ml.venda('48000000001'); self.ml.venda('48000000002')
        d = self.imprimir('48000000001', '48000000002')
        self.assertTrue(d['arquivo'])
        self.assertEqual(self.sit(d), {'48000000001': 'OK', '48000000002': 'OK'})
        self.assertEqual(self.anota.call_args[0][0][0]['tipo'], 'GERADA')
        d = self.imprimir('48000000001')
        self.assertIsNone(d['arquivo'])
        self.assertEqual(self.sit(d), {'48000000001': 'REPETIDA'})
        self.assertEqual(self.ml.baixadas, [['48000000001', '48000000002']])

    def test_reimpressao_exige_nome_e_motivo_e_fica_no_registro(self):
        self.ml.venda('48000000001')
        self.imprimir('48000000001')
        self.post('imprimir', 400, quem='Ana', formato='pdf', envios=[{'conta': 'ML19', 'envio': '48000000001'}], autorizado_por='Rê')
        d = self.imprimir('48000000001', autorizado_por='Rê', motivo='rasgou')
        self.assertTrue(d['arquivo'])
        self.assertIn('reimpressao', d['nome'])
        self.assertEqual(self.acoes(), ['IMPRESSA', 'REIMPRESSA'])
        self.assertEqual(registro.ler(['48000000001'])['48000000001']['vezes'], 2)

    def test_dois_computadores_ao_mesmo_tempo(self):
        ids = ['480000001%02d' % i for i in range(12)]
        for e in ids:
            self.ml.venda(e)
        infos = [expedicao.ler_envio('ML19', 'tk-19', '19', e) for e in ids]
        saidas, pronto = [], threading.Barrier(5)

        def um(n):
            pronto.wait()
            saidas.append(registro.reservar_impressao(infos if n % 2 else infos[::-1], 'PC%d' % n))
        ts = [threading.Thread(target=um, args=(n,)) for n in range(5)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(len(saidas), 5)
        for e in ids:
            self.assertEqual(sum(s[e]['ok'] for s in saidas), 1)

    def test_cancelada_nao_imprime(self):
        self.ml.venda('48000000001', pedidos={'2000000001': 'cancelled'})
        self.ml.venda('48000000002', status='cancelled', sub='')
        self.ml.venda('48000000003')
        d = self.imprimir('48000000001', '48000000002', '48000000003')
        self.assertEqual(self.sit(d), {'48000000001': 'CANCELADA', '48000000002': 'CANCELADA', '48000000003': 'OK'})
        self.assertEqual(self.ml.baixadas, [['48000000003']])

    def test_sem_conferir_nao_imprime(self):
        self.ml.venda('48000000001')
        self.ml.fora.add('/orders/2000048000000001')
        self.assertEqual(self.sit(self.imprimir('48000000001')), {'48000000001': 'ERRO'})
        self.assertEqual(self.ml.baixadas, [])

    def test_sem_nota_full_e_pagamento_estranho(self):
        self.ml.venda('48000000001', sub='invoice_pending')
        self.ml.venda('48000000002', log='fulfillment')
        self.ml.venda('48000000003', pedidos={'2000000003': 'partially_refunded'})
        self.assertEqual(set(self.sit(self.imprimir('48000000001', '48000000002', '48000000003')).values()), {'PULADO'})

    def test_ja_impressa_por_fora(self):
        self.ml.venda('48000000001', sub='printed'); self.ml.venda('48000000002')
        self.geradas.side_effect = lambda itens: {n: {'ultima': '27/12/2026'} for n, i in enumerate(itens) if i['envio'] == '48000000002'}
        self.assertEqual(self.sit(self.imprimir('48000000001', '48000000002')), {'48000000001': 'REPETIDA', '48000000002': 'REPETIDA'})
        self.assertTrue(self.imprimir('48000000001', autorizado_por='Rê', motivo='sumiu')['arquivo'])

    def test_ml_recusa_o_arquivo_libera_de_novo(self):
        self.ml.venda('48000000001')
        self.ml.etiqueta_erro = Resp(400, {'message': 'not_printable_status'})
        d = self.imprimir('48000000001')
        self.assertEqual(self.sit(d), {'48000000001': 'ERRO'})
        self.assertIn('not_printable_status', d['resultados'][0]['mensagem'])
        self.ml.etiqueta_erro = None
        self.assertEqual(self.sit(self.imprimir('48000000001')), {'48000000001': 'OK'})

    def test_zebra_vem_em_zip(self):
        self.ml.venda('48000000001')
        b = io.BytesIO()
        with zipfile.ZipFile(b, 'w') as z:
            z.writestr('Etiqueta de envio.txt', '^XA^FDoi^FS^XZ')
        self.ml.corpo_etiqueta = b.getvalue()
        import base64
        self.assertEqual(base64.b64decode(self.imprimir('48000000001', formato='zpl')['arquivo']), b'^XA^FDoi^FS^XZ')

    def test_planilha_fora_do_ar_nao_imprime(self):
        self.ml.venda('48000000001')
        self.geradas.side_effect = fontes.FonteIndisponivel('fora')
        self.post('imprimir', 503, quem='Ana', formato='pdf', envios=[{'conta': 'ML19', 'envio': '48000000001'}])
        self.assertEqual(registro.ler(['48000000001']), {})


class TestNota(Base):
    def test_emite_uma_vez_com_todos_os_pedidos(self):
        self.ml.venda('48000000001', sub='invoice_pending', pedidos={'2000000001': 'paid', '2000000002': 'paid', '2000000003': 'cancelled'}, pack=900)
        self.assertEqual(self.nota('48000000001')[0]['status'], 'OK')
        self.assertEqual(self.ml.posts, [(fontes.API + '/users/19/invoices/orders', {'orders': [2000000001, 2000000002]})])
        self.assertEqual(self.nota('48000000001')[0]['status'], 'OK')          # o ML ainda mostra invoice_pending: acha a nota e não pede outra
        self.assertEqual(len(self.ml.posts), 1)

    def test_queda_nao_repete(self):
        self.ml.venda('48000000001', sub='invoice_pending')
        self.ml.nota_modo = 'queda'
        self.assertEqual(self.nota('48000000001')[0]['status'], 'AGUARDE')
        self.ml.nota_modo = 'ok'
        self.assertEqual(self.nota('48000000001')[0]['status'], 'PULADO')
        self.assertEqual(len(self.ml.posts), 1)
        with banco.transacao() as t:
            t.sql('UPDATE exp_envios SET nf_em = ?', [registro.agora(11)])
        self.assertEqual(self.nota('48000000001')[0]['status'], 'OK')

    def test_recusa_mostra_motivo_e_deixa_tentar(self):
        self.ml.venda('48000000001', sub='invoice_pending')
        self.ml.nota_modo = 'recusa'
        r = self.nota('48000000001')[0]
        self.assertEqual(r['status'], 'ERRO')
        self.assertIn('CPF', r['mensagem'])
        self.ml.nota_modo = 'ok'
        self.assertEqual(self.nota('48000000001')[0]['status'], 'OK')

    def test_nao_emite(self):
        self.ml.venda('48000000001', sub='invoice_pending', pedidos={'2000000001': 'cancelled'})
        self.ml.venda('48000000002')
        self.ml.venda('48000000003', sub='invoice_pending')
        self.ml.fora.add('/users/19/invoices/orders/2000048000000003')
        self.ml.venda('48000000004', sub='invoice_pending')
        self.ml.notas['2000048000000004'] = {'status': 'canceled'}
        self.assertEqual([r['status'] for r in self.nota('48000000001', '48000000002', '48000000003', '48000000004')], ['CANCELADA', 'PULADO', 'ERRO', 'PULADO'])
        self.assertEqual(self.ml.posts, [])
        self.post('nota', 400, quem='Ana', envios=[{'conta': 'ML19', 'envio': '48000000002'}])


class TestBipe(Base):
    def test_fluxo_e_repeticao(self):
        self.ml.venda('48000000001')
        self.imprimir('48000000001')
        self.assertEqual(self.bipar('48000000001', 'coleta')['titulo'], 'AINDA NÃO FOI EMBALADA')
        r = self.bipar('{"id":"48000000001","t":"lm"}')
        self.assertEqual((r['cor'], r['itens'][0]['qtd']), ('verde', 2))
        r = self.bipar('48000000001', quem='Caio')
        self.assertEqual(r['cor'], 'amarelo')
        self.assertIn('Beto', r['texto'])
        self.assertEqual(self.bipar('48000000001', 'consultar')['cor'], 'verde')
        self.assertEqual(self.bipar('48000000001', 'coleta')['cor'], 'verde')
        self.assertEqual(self.bipar('48000000001', 'coleta')['cor'], 'amarelo')
        self.assertEqual(self.bipar('48000000001')['cor'], 'amarelo')
        self.assertEqual(self.acoes(), ['IMPRESSA', 'EMBALADA', 'COLETADA'])

    def test_cancelada_no_meio(self):
        self.ml.venda('48000000001', conta='ML44')
        self.assertEqual(self.bipar('48000000001')['cor'], 'verde')             # etiqueta de fora (UpSeller): também controla
        self.ml.pedidos['2000048000000001']['status'] = 'cancelled'
        r = self.bipar('48000000001', 'coleta')
        self.assertEqual(r['titulo'], 'CANCELADA: NÃO ENVIAR')
        self.assertIn('pilha', r['texto'])
        self.assertEqual([a['envio'] for a in registro.abertas()], ['48000000001'])
        self.assertEqual(self.post('separadas', quem='Ana', envios=[{'conta': 'ML44', 'envio': '48000000001'}])['separadas'], 1)
        self.assertEqual(registro.abertas(), [])

    def test_ml_fora_do_ar_nunca_fica_verde(self):
        self.ml.venda('48000000001')
        for c in ('/shipments/48000000001', '/shipments/48000000001/items', '/orders/2000048000000001'):
            self.ml.fora = {c}
            self.assertEqual(self.bipar('48000000001')['cor'], 'vermelho', c)
        self.assertEqual(self.acoes(), [])

    def test_parcial_mostra_so_o_que_vai(self):
        self.ml.venda('48000000001', pedidos={'2000000001': 'paid', '2000000002': 'cancelled'}, pack=9)
        r = self.bipar('48000000001')
        self.assertEqual((r['cor'], [i['sku'] for i in r['itens']]), ('verde', ['VP50_001']))
        self.assertIn('parte deste carrinho', r['texto'])

    def test_outros_vermelhos(self):
        self.ml.venda('48000000001', sub='invoice_pending')
        self.assertEqual(self.bipar('48000000001')['cor'], 'vermelho')
        self.assertEqual(self.bipar('48999999999')['titulo'], 'Etiqueta não encontrada')
        self.assertIn('nota fiscal', self.bipar('3' * 44)['texto'])
        self.post('bipar', 400, codigo='48000000001', modo='embalar', quem='')

    def test_codigos(self):
        for t in ('48895740512', ' 48895740512\n', '{"id":"48895740512","sender_id":1259113738}', '`^id^Ç^48895740512^,^sender?id^Ç1259113738', '{"sender_id":1259113738,"id":"48895740512"}'):
            self.assertEqual(expedicao.ler_codigo(t), '48895740512', t)
        for t in ('', 'abc', '3' * 44, '{"sender_id":1259113738}'):
            self.assertEqual(expedicao.ler_codigo(t), '', t)

    def test_desfazer(self):
        self.ml.venda('48000000001')
        self.imprimir('48000000001'); self.bipar('48000000001')
        self.post('desfazer-bipe', 400, envio='48000000001', quem='Ana', motivo='')
        self.assertTrue(self.post('desfazer-bipe', envio='48000000001', quem='Ana', motivo='pacote errado')['feito'])
        self.assertEqual(registro.ler(['48000000001'])['48000000001']['etapa'], 'IMPRESSA')

    def test_conferir(self):
        for e in ('48000000001', '48000000002', '48000000003'):
            self.ml.venda(e)
        self.imprimir('48000000001', '48000000002', '48000000003')
        self.ml.pedidos['2000048000000001']['status'] = 'cancelled'
        self.ml.envios['48000000002']['corpo']['status'] = 'shipped'
        d = self.post('conferir', envios=[{'conta': 'ML19', 'envio': e} for e in ('48000000001', '48000000002', '48000000003')])
        self.assertEqual(self.sit(d), {'48000000001': 'CANCELADA', '48000000002': 'SAIU', '48000000003': 'OK'})
        e = self.post('estado', envios=['48000000003'])
        self.assertEqual({a['envio']: a['etapa'] for a in e['abertas']}, {'48000000001': 'CANCELADA', '48000000003': 'IMPRESSA'})


class TestTelas(Base):
    def test_paginas_e_historico(self):
        for p in ('/expedicao', '/bipar'):
            self.assertEqual(self.c.get(p).status_code, 200)
        self.ml.venda('48000000001'); self.imprimir('48000000001')
        r = self.c.post('/api/expedicao/historico', json={'de': registro.agora()[:10], 'ate': registro.agora()[:10]})
        self.assertTrue(r.data.startswith(b'PK'))

    def test_sem_banco_trava(self):
        self.ml.venda('48000000001')
        with mock.patch.dict(os.environ, {'EXP_BANCO_URL': ''}):
            self.assertIn('ainda não está ligado', self.c.get('/expedicao').get_data(as_text=True))
            self.post('imprimir', 503, quem='Ana', formato='pdf', envios=[{'conta': 'ML19', 'envio': '48000000001'}])
        self.assertEqual(self.ml.baixadas, [])
        with mock.patch.dict(os.environ, {'RENDER': '1', 'EXP_BANCO_URL': 'sqlite:///x.db'}):
            self.assertRaises(banco.BancoIndisponivel, banco.transacao().__enter__)


if __name__ == '__main__':
    unittest.main()
