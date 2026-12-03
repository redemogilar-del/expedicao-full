import io
import json
import os
import sys
import unittest
from unittest import mock

import pymupdf as fitz

import test_skus          # define as variáveis EXP_* de teste
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import app as app_mod
import etiquetas
import fontes

MM = 72 / 25.4


def pdf_upseller(casos):
    """PDF parecido com o do UpSeller (etiqueta personalizada 10x15): cabeçalho UP… + data, etiqueta e o rodapé de SKUs.
    casos: lista de (plataforma, itens), itens = [(linha1, linha2, qtd)] ou None (etiqueta sem rodapé)."""
    doc = fitz.open()
    for n, (plat, itens) in enumerate(casos):
        pg = doc.new_page(width=100 * MM, height=150 * MM)
        pg.insert_text((10, 10), 'UP51AX0689%02d 03/12/2026 12:22:58' % n, fontsize=6)
        pg.insert_text((265, 10), '1/1', fontsize=6)
        pg.draw_rect(fitz.Rect(10, 16, 274, 360), width=0.8)
        if plat == 'ML':
            pg.insert_text((40, 30), 'MOGICOR DISTRIBUIDORA LTD #1259113738', fontsize=6)
            pg.insert_text((40, 52), 'Envio: 486484020%02d' % n, fontsize=6)
            pg.insert_text((170, 75), 'Despachar: sabado 28/nov', fontsize=6)
        elif plat == 'SHOPEE':
            pg.insert_text((20, 40), 'Shopee Xpress BR262429788341L', fontsize=8)
            pg.insert_text((20, 60), 'Pedido: 261203VYB7PQ3G', fontsize=8)
        else:
            pg.insert_text((20, 40), 'J&T EXPRESS TikTok', fontsize=10)
        if itens:
            y = 372
            pg.insert_text((10, y), 'SKU: %d; Total Items: %d; #UP51AX0689%02d; Deadline:28/11/2026' % (len(itens), sum(i[2] for i in itens), n), fontsize=6.5)
            for k, (a, b, q) in enumerate(itens, 1):
                y += 8
                pg.insert_text((10, y), '%d. %s' % (k, a), fontsize=6)
                pg.insert_text((250, y), '*%d' % q, fontsize=6)
                if b:
                    y += 8
                    pg.insert_text((10, y), b, fontsize=6)
    return doc.tobytes()


CASOS = [
    ('ML', [('VP4O_15m2 (Mantatec Vp50) / Tecido Estruturante Mantatec Vp50', 'Para Impermeabilizacao De 1,5 M X 10 M', 1)]),
    ('ML', [('DREN0_1OO_25 / Dreno 2. geral', '', 2), ('VP4O_40m2 / Bidim Vp50', '', 1), ('@CR_10 (Branco) / Acrilico 10L', '', 3)]),
    ('SHOPEE', [('ACR_05 / Acrilico 5L', '', 1)]),
    ('TIKTOK', None),
    ('ML', [('BAR_01 / Barra', '', 6)]),
]


class TestLeitura(unittest.TestCase):
    def setUp(self):
        self.pdf = pdf_upseller(CASOS)
        self.etqs = etiquetas.ler(self.pdf)

    def test_rodape_variacao_e_quantidade_fora_de_ordem(self):
        e = next(x for x in self.etqs if x['pagina'] == 0)
        self.assertEqual(e['itens'], [{'sku_original': 'VP4O_15m2', 'sku': 'VP40_15m2', 'variacao': 'Mantatec Vp50',
                                       'descricao': 'Tecido Estruturante Mantatec Vp50 Para Impermeabilizacao De 1,5 M X 10 M', 'qtd': 1}])
        self.assertEqual((e['plataforma'], e['envio'], e['despachar'], e['upseller']), ('ML', '48648402000', 'sabado 28/nov', 'UP51AX068900'))

    def test_varios_produtos_e_numero_dentro_do_titulo(self):
        e = next(x for x in self.etqs if x['pagina'] == 1)
        self.assertEqual([(i['sku'], i['qtd']) for i in e['itens']], [('DRENO_100_25', 2), ('VP40_40m2', 1), ('ACR_10', 3)])
        self.assertEqual(e['grupo'], 'ACR')       # a família vem do SKU que fica primeiro na ordem alfabética

    def test_ordem_alfabetica_e_sem_sku_no_fim(self):
        self.assertEqual([e['pagina'] for e in self.etqs], [1, 2, 4, 0, 3])
        self.assertEqual([e['seq'] for e in self.etqs], [1, 2, 3, 4, 5])
        self.assertEqual(self.etqs[-1]['plataforma'], 'TIKTOK')
        self.assertFalse(self.etqs[-1]['itens'])
        shopee = next(x for x in self.etqs if x['plataforma'] == 'SHOPEE')
        self.assertEqual((shopee['conta'], shopee['pedido']), ('Shopee', '261203VYB7PQ3G'))

    def test_sku_legivel(self):
        self.assertEqual(etiquetas.sku_legivel('SUPƐR_PR0_M@RF'), 'SUPER_PRO_MARF')
        self.assertEqual(etiquetas.sku_legivel('DR£N0_1OO_1O'), 'DRENO_100_10')           # 0/O trocados de propósito
        self.assertEqual(etiquetas.sku_legivel('GR@N!T!N@_2Okg'), 'GRANITINA_20kg')
        self.assertEqual(etiquetas.sku_legivel('C0NDU!T£_3.4p0l_1Om'), 'CONDUITE_3.4pol_10m')
        self.assertEqual(etiquetas.sku_legivel('VP4O_4Om2'), 'VP40_40m2')
        self.assertEqual(etiquetas.sku_legivel('Cadеira'), 'Cadeira')         # "е" cirílico
        self.assertEqual(etiquetas.grupo_do_sku('VP4O_40m2'), 'VP')

    def test_conta_pelo_remetente(self):
        self.assertEqual(etiquetas.conta_do_remetente('MOGICOR DISTRIBUIDORA LTD #1259113738\nAvenida X'), 'ML44')
        self.assertEqual(etiquetas.conta_do_remetente('VEDAPRO DISTRIBUIDORA EIR #201547462\n'), 'ML19')
        self.assertEqual(etiquetas.conta_do_remetente('OUTRA LOJA #999999999\n'), '')
        e = next(x for x in self.etqs if x['pagina'] == 0)
        self.assertEqual(e['conta'], 'ML44')             # o PDF de teste usa o remetente da MOGICOR

    def test_rodape_do_pdf_real(self):
        # como vem no PDF do UpSeller de 03/12/2026: sem título, e a quantidade > 1 entre parênteses na linha de baixo
        _, itens = etiquetas._rodape('SKU: 1; Total Items: 2; #UP51AX068261; Deadline:04/12/2026\n1. GR@N!T!N@_2Okg (Branco)\n( *2 )\n')
        self.assertEqual([(i['sku'], i['variacao'], i['qtd']) for i in itens], [('GRANITINA_20kg', 'Branco', 2)])
        _, itens = etiquetas._rodape('SKU: 1; Total Items: 1; #UP51AX068367; Deadline:04/12/2026\n1. K!T_2un_M@NT@T£C_4_C£R@M!C@ (Cerâmica,Cerâmica)\n*1\n')
        self.assertEqual([(i['sku'], i['variacao'], i['qtd']) for i in itens], [('KIT_2un_MANTATEC_4_CERAMICA', 'Cerâmica,Cerâmica', 1)])

    def test_gerar_pdf_10x15(self):
        saida = etiquetas.gerar(self.pdf, self.etqs)
        doc = fitz.open(stream=saida, filetype='pdf')
        self.assertEqual(doc.page_count, 5)
        self.assertAlmostEqual(doc[0].rect.width, 100 * MM, places=0)
        self.assertAlmostEqual(doc[0].rect.height, 150 * MM, places=0)
        texto = doc[0].get_text()
        self.assertIn('ACR_10', texto)
        self.assertIn('Nº 1/5', texto)
        self.assertIn('Envio: 48648402001', texto)          # a etiqueta original continua lá (vetor, não imagem)

    def test_pequena_40x40_2_por_venda_mesma_ordem(self):
        doc = fitz.open(stream=etiquetas.gerar_pequena(self.etqs, '03/12/2026 22:55'), filetype='pdf')
        partes = sum(max(1, -(-len(e['itens']) // etiquetas.PEQ_ITENS)) for e in self.etqs)
        self.assertEqual(doc.page_count, 2 * partes)
        self.assertAlmostEqual(doc[0].rect.width, 40 * MM, places=0)
        self.assertAlmostEqual(doc[0].rect.height, 40 * MM, places=0)
        t0, t1, t2 = doc[0].get_text(), doc[1].get_text(), doc[2].get_text()
        self.assertIn('Nº 1/5', t0)
        self.assertIn('DENTRO', t0)
        self.assertIn('Nº 1/5', t1)
        self.assertIn('FORA', t1)
        self.assertIn('Nº 2/5', t2)
        self.assertIn('ACR_10', t0)
        self.assertIn('03/12/2026 22:55', t0)               # data e hora da impressão
        self.assertNotIn('Envio: 486', t0)                  # sem a etiqueta original: só SKU e quantidade

    def test_pequena_venda_com_4_produtos_vira_2_partes(self):
        e = {'seq': 1, 'conta': 'ML19', 'itens': [{'sku': 'A_%d' % n, 'qtd': n} for n in range(1, 5)]}
        doc = fitz.open(stream=etiquetas.gerar_pequena([e]), filetype='pdf')
        self.assertEqual(doc.page_count, 4)
        self.assertIn('(1/2)', doc[0].get_text())
        self.assertIn('A_4', doc[2].get_text())

    def test_grande_tem_data_hora_da_impressao(self):
        doc = fitz.open(stream=etiquetas.gerar(self.pdf, self.etqs, impresso='03/12/2026 22:55'), filetype='pdf')
        self.assertIn('Impresso em 03/12/2026 22:55', doc[0].get_text())

    def test_pdf_invalido(self):
        with self.assertRaises(etiquetas.PdfInvalido):
            etiquetas.ler(b'isto nao e pdf')

    def test_coleta(self):
        self.assertEqual(etiquetas.texto_coleta('2026-11-28T14:00:00.000-03:00'), 'sáb 28/11 14:00')
        self.assertEqual(etiquetas.texto_coleta('2026-11-28T14:00:00', '09:30'), 'sáb 28/11 09:30')
        self.assertEqual(etiquetas.texto_coleta(''), '')


class Resp:
    def __init__(self, status, dados=None):
        self.status_code, self.dados = status, dados

    def json(self):
        return self.dados


class TestRotas(unittest.TestCase):
    def setUp(self):
        app_mod.app.config['TESTING'] = True
        self.c = app_mod.app.test_client()
        self.assertEqual(self.c.post('/login', data={'usuario': 'admin', 'senha': 'senha-de-teste'}).status_code, 302)
        self.pdf = pdf_upseller(CASOS)

    def test_pagina_no_menu(self):
        html = self.c.get('/etiquetas').get_data(as_text=True)
        self.assertIn('Etiquetas UpSeller', html)

    def test_ler(self):
        d = self.c.post('/api/etiquetas/ler', data={'arquivo': (io.BytesIO(self.pdf), 'etq.pdf')}).get_json()
        self.assertTrue(d['ok'])
        self.assertEqual(d['resumo'], {'etiquetas': 5, 'sem_sku': 1, 'por_plataforma': {'ML': 3, 'SHOPEE': 1, 'TIKTOK': 1}, 'varios_produtos': 1})

    def test_ler_recusa_nao_pdf(self):
        r = self.c.post('/api/etiquetas/ler', data={'arquivo': (io.BytesIO(b'oi'), 'x.pdf')})
        self.assertEqual(r.status_code, 400)

    def test_ml_acha_a_conta_dona_do_envio(self):
        def get(url, headers=None, timeout=None):
            tk = headers['Authorization']
            if url.endswith('/shipments/48648402000'):
                if tk != 'Bearer tk-ML44':
                    return Resp(403)
                return Resp(200, {'order_id': 2000011, 'lead_time': {'estimated_handling_limit': {'date': '2026-11-28T14:00:00.000-03:00'}}})
            if url.endswith('/orders/2000011'):
                return Resp(200, {'id': 2000011, 'pack_id': 2000099})
            return Resp(404)
        with mock.patch.object(fontes, 'token', side_effect=lambda c: 'tk-' + c), mock.patch.object(fontes._SESS, 'get', side_effect=get):
            d = self.c.post('/api/etiquetas/ml', json={'envios': ['48648402000', '123']}).get_json()
        self.assertTrue(d['somente_leitura'])
        self.assertEqual(d['info'][0], {'envio': '48648402000', 'conta': 'ML44', 'pedido': '2000011', 'venda': '2000099', 'coleta_dt': '2026-11-28T14:00', 'erro': ''})
        self.assertEqual(len(d['info']), 1)            # '123' não é nº de envio válido e nem é consultado

    def test_ml_pedido_pelos_itens_do_envio_e_conta_da_etiqueta_primeiro(self):
        chamadas = []

        def get(url, headers=None, timeout=None):
            chamadas.append((headers['Authorization'], url.rsplit('/', 2)[-2:]))
            if headers['Authorization'] != 'Bearer tk-ML19':
                return Resp(403)
            if url.endswith('/shipments/48711291192'):
                return Resp(200, {'status': 'ready_to_ship'})                 # sem order_id
            if url.endswith('/shipments/48711291192/items'):
                return Resp(200, [{'order_id': 2000014000001, 'item_id': 'MLB1'}])
            if url.endswith('/orders/2000014000001'):
                return Resp(200, {'id': 2000014000001, 'pack_id': None})
            return Resp(404)
        with mock.patch.object(fontes, 'token', side_effect=lambda c: 'tk-' + c), mock.patch.object(fontes._SESS, 'get', side_effect=get):
            d = self.c.post('/api/etiquetas/ml', json={'envios': ['48711291192'], 'contas': {'48711291192': 'ML19'}}).get_json()
        self.assertEqual((d['info'][0]['conta'], d['info'][0]['venda'], d['info'][0]['erro']), ('ML19', '2000014000001', ''))
        self.assertEqual(chamadas[0][0], 'Bearer tk-ML19')                  # a conta lida na etiqueta vem primeiro

    def test_rota_pequena_e_nomes_dos_arquivos(self):
        dados = {'extras': '{}', 'impresso': '03/12/2026 22:55'}
        r = self.c.post('/api/etiquetas/pequena', data=dict(dados, arquivo=(io.BytesIO(self.pdf), 'etq.pdf')))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, 'application/pdf')
        self.assertIn('pequena_03-12-2026_22-55.pdf', r.headers['Content-Disposition'])
        self.assertAlmostEqual(fitz.open(stream=r.data, filetype='pdf')[0].rect.width, 40 * MM, places=0)
        r = self.c.post('/api/etiquetas/gerar', data=dict(dados, arquivo=(io.BytesIO(self.pdf), 'etq.pdf')))
        self.assertIn('grande_03-12-2026_22-55.pdf', r.headers['Content-Disposition'])
        r = self.c.post('/api/etiquetas/gerar', data={'arquivo': (io.BytesIO(self.pdf), 'etq.pdf'), 'impresso': 'x/../y'})
        self.assertRegex(r.headers['Content-Disposition'], r'grande_\d{2}-\d{2}-\d{4}_\d{2}-\d{2}\.pdf')   # inválida: usa a hora do servidor

    def test_gerar_com_extras(self):
        extras = {'0': {'conta': 'ML44', 'pedido': '2000099', 'coleta_dt': '2026-11-28T14:00'}, '2': {'conta': 'ML19'}}
        r = self.c.post('/api/etiquetas/gerar', data={'arquivo': (io.BytesIO(self.pdf), 'etq.pdf'), 'extras': json.dumps(extras), 'hora': '15:30'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, 'application/pdf')
        doc = fitz.open(stream=r.data, filetype='pdf')
        textos = [doc[i].get_text() for i in range(doc.page_count)]
        textos = [t.replace('_\n', '_') for t in textos]            # o SKU pode quebrar no _
        vp = next(t for t in textos if 'VP40_15m2' in t and 'Mantatec' in t)
        self.assertIn('ML44', vp)
        self.assertIn('Pedido 2000099', vp)
        self.assertIn('sáb 28/11 15:30', vp)
        shopee = next(t for t in textos if 'ACR_05' in t)
        self.assertNotIn('ML19', shopee)              # extra de conta do ML não vale para etiqueta da Shopee


if __name__ == '__main__':
    unittest.main()
