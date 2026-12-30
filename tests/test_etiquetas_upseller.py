import io
import json
import os
import re
import sys
import unittest
from unittest import mock

import pymupdf as fitz

import test_skus          # define as variáveis EXP_* de teste
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import app as app_mod
import elisson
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

    def test_sku_com_parenteses_colados_nao_vira_variacao(self):
        i = etiquetas._item('K!T_C0NDU!T£_3.4p0l_1Om_(10un_CX_LUZ_PT4.2) / Kit Conduíte', 1)
        self.assertEqual(i['sku'], 'KIT_CONDUITE_3.4pol_10m_10un_CX_LUZ_PT4.2')
        self.assertEqual(i['variacao'], '')
        j = etiquetas._item('VP4O_15m2 (Mantatec Vp50) / Tecido', 1)           # variação com espaço continua separada
        self.assertEqual((j['sku'], j['variacao']), ('VP40_15m2', 'Mantatec Vp50'))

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

    def test_pequena_60x40_2_por_venda_mesma_ordem(self):
        doc = fitz.open(stream=etiquetas.gerar_pequena(self.etqs, '03/12/2026 22:55'), filetype='pdf')
        partes = sum(max(1, -(-len(e['itens']) // etiquetas.PEQ_ITENS)) for e in self.etqs)
        self.assertEqual(doc.page_count, 2 * partes)
        self.assertAlmostEqual(doc[0].rect.width, 60 * MM, places=0)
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


class PlanilhaGeradas:
    """Aba 'Etiquetas geradas' simulada (mesma regra do apps_script/etiquetas_geradas.gs: casa por pedido, envio ou nº UpSeller)."""
    def __init__(self):
        self.linhas = []

    @staticmethod
    def _chaves(x):
        return {p + str(x.get(c) or '') for p, c in (('P:', 'pedido'), ('E:', 'envio'), ('U:', 'upseller')) if x.get(c)}

    def consultar(self, itens):
        saida = {}
        for i, x in enumerate(itens):
            vistos = [r for r in self.linhas if self._chaves(r) & self._chaves(x)]
            if vistos:
                saida[i] = {'primeira': '01/12/2026 10:00:00', 'ultima': '01/12/2026 10:00:00', 'vezes': len(vistos),
                            'autorizado_por': vistos[-1]['autorizado_por'], 'motivo': vistos[-1]['motivo']}
        return saida

    def registrar(self, regs):
        self.linhas.extend(regs)
        return {'gravados': len(regs)}


def tudo_de_pe(teste):
    """As vendas do PDF de teste estão de pé no ML e na Shopee (sem rede)."""
    app_mod._SITUACAO.clear()
    teste.addCleanup(app_mod._SITUACAO.clear)
    for nome, falso in (('_ler_situacao_ml', lambda envios_, contas: {e: 'ok' for e in envios_}), ('_ler_situacao_shopee', lambda sns: {s: 'ok' for s in sns})):
        p = mock.patch.object(app_mod, nome, side_effect=falso)
        p.start()
        teste.addCleanup(p.stop)


class TestRotas(unittest.TestCase):
    def setUp(self):
        tudo_de_pe(self)
        app_mod.app.config['TESTING'] = True
        self.c = app_mod.app.test_client()
        self.assertEqual(self.c.post('/login', data={'usuario': 'admin', 'senha': 'senha-de-teste'}).status_code, 302)
        self.pdf = pdf_upseller(CASOS)
        self.planilha = PlanilhaGeradas()
        for nome in ('etiquetas_geradas_consultar', 'etiquetas_geradas_registrar'):
            p = mock.patch.object(fontes, nome, side_effect=getattr(self.planilha, nome.rsplit('_', 1)[1]))
            p.start()
            self.addCleanup(p.stop)

    def test_pagina_no_menu(self):
        html = self.c.get('/etiquetas').get_data(as_text=True)
        self.assertIn('Etiquetas UpSeller', html)

    def test_ler(self):
        d = self.c.post('/api/etiquetas/ler', data={'arquivo': (io.BytesIO(self.pdf), 'etq.pdf')}).get_json()
        self.assertTrue(d['ok'])
        self.assertEqual(d['resumo'], {'etiquetas': 5, 'sem_sku': 1, 'por_plataforma': {'ML': 3, 'SHOPEE': 1, 'TIKTOK': 1}, 'varios_produtos': 1, 'mantas': 0, 'manta_fora': []})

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
        self.assertEqual(d['info'][0], {'envio': '48648402000', 'conta': 'ML44', 'pedido': '2000011', 'venda': '2000099', 'coleta_dt': '2026-11-28T14:00', 'situacao': '', 'erro': '', 'itens': []})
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
        self.assertAlmostEqual(fitz.open(stream=r.data, filetype='pdf')[0].rect.width, 60 * MM, places=0)
        r = self.c.post('/api/etiquetas/gerar', data=dict(dados, arquivo=(io.BytesIO(self.pdf), 'etq.pdf')))
        self.assertIn('grande_03-12-2026_22-55.pdf', r.headers['Content-Disposition'])
        r = self.c.post('/api/etiquetas/gerar', data={'arquivo': (io.BytesIO(self.pdf), 'etq.pdf'), 'impresso': 'x/../y', 'autorizado_por': 'Teste', 'motivo': 'gerar de novo'})
        self.assertRegex(r.headers['Content-Disposition'], r'grande_reimpressao_\d{2}-\d{2}-\d{4}_\d{2}-\d{2}\.pdf')   # (2ª vez, autorizada) inválida: usa a hora do servidor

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


    def _gerar(self, **campos):
        return self.c.post('/api/etiquetas/gerar', data=dict(campos, arquivo=(io.BytesIO(self.pdf), 'etq.pdf'), impresso='07/12/2026 14:00'))

    def test_registra_e_bloqueia_a_segunda_vez(self):
        r = self._gerar()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(self.planilha.linhas), 5)                     # a TikTok sem rodapé também entra, pelo nº UP do cabeçalho
        self.assertTrue(all(x['tipo'] == 'GERADA' and x['arquivo'] == 'grande_07-12-2026_14-00.pdf' for x in self.planilha.linhas))
        self.assertEqual(r.headers['X-Etiquetas-Reimpressas'], '0')
        r = self._gerar()
        self.assertEqual(r.status_code, 409)
        d = r.get_json()
        self.assertFalse(d['ok'])
        self.assertEqual((len(d['repetidas']), d['total']), (5, 5))
        self.assertEqual(len(self.planilha.linhas), 5)                     # nada foi anotado nem entregue
        r = self._gerar(autorizado_por='Jo', motivo='x')                   # motivo curto demais
        self.assertEqual(r.status_code, 409)
        self.assertIn('motivo', r.get_json()['error'])

    def test_reimpressao_autorizada_grava_nome_e_motivo(self):
        self._gerar()
        r = self._gerar(autorizado_por='  Maria   Souza ', motivo='Etiqueta rasgou na impressora')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, 'application/pdf')
        self.assertEqual(r.headers['X-Etiquetas-Reimpressas'], '5')
        self.assertIn('grande_reimpressao_07-12-2026_14-00.pdf', r.headers['Content-Disposition'])
        novas = self.planilha.linhas[5:]
        self.assertEqual(len(novas), 5)
        self.assertTrue(all(x['tipo'] == 'REIMPRESSAO' and x['autorizado_por'] == 'Maria Souza' and x['motivo'] == 'Etiqueta rasgou na impressora' for x in novas))

    def test_so_as_novas_e_mistura(self):
        self.planilha.linhas.append({'pedido': '', 'envio': '48648402000', 'upseller': '', 'autorizado_por': '', 'motivo': ''})   # 1ª etiqueta do ML já saiu antes
        r = self._gerar()
        self.assertEqual(r.status_code, 409)
        rep = r.get_json()['repetidas']
        self.assertEqual([x['envio'] for x in rep], ['48648402000'])
        r = self._gerar(pular=json.dumps([rep[0]['pagina']]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(fitz.open(stream=r.data, filetype='pdf').page_count, 4)
        self.assertNotIn('48648402000', {x['envio'] for x in self.planilha.linhas[1:]})
        self.assertTrue(all(x['tipo'] == 'GERADA' for x in self.planilha.linhas[1:]))
        r = self.c.post('/api/etiquetas/pequena', data={'arquivo': (io.BytesIO(self.pdf), 'etq.pdf'), 'pular': json.dumps([rep[0]['pagina']])})
        self.assertEqual(r.status_code, 200)

    def test_novas_saem_e_depois_so_as_barradas_com_autorizacao(self):
        self.planilha.linhas.append({'pedido': '', 'envio': '48648402000', 'upseller': '', 'autorizado_por': '', 'motivo': ''})
        rep = self._gerar().get_json()['repetidas']
        barradas = [x['pagina'] for x in rep]
        r = self._gerar(pular=json.dumps(barradas))                       # 1) as novas saem na hora
        self.assertEqual(fitz.open(stream=r.data, filetype='pdf').page_count, 4)
        novas = [p for p in range(5) if p not in barradas]
        r = self._gerar(pular=json.dumps(novas))                          # 2) só as barradas, sem autorização: barrada
        self.assertEqual(r.status_code, 409)
        r = self._gerar(pular=json.dumps(novas), autorizado_por='Ana', motivo='Etiqueta perdida')   # 3) autorizada
        self.assertEqual(r.status_code, 200)
        self.assertEqual(fitz.open(stream=r.data, filetype='pdf').page_count, 1)
        self.assertEqual(r.headers['X-Etiquetas-Reimpressas'], '1')
        ultima = self.planilha.linhas[-1]
        self.assertEqual((ultima['envio'], ultima['tipo'], ultima['autorizado_por']), ('48648402000', 'REIMPRESSAO', 'Ana'))
        self.assertEqual(len(self.planilha.linhas), 1 + 4 + 1)            # cada etiqueta anotada uma vez por geração
        r = self.c.post('/api/etiquetas/pequena', data={'arquivo': (io.BytesIO(self.pdf), 'etq.pdf'), 'pular': json.dumps(novas), 'reimpressao': '1', 'impresso': '07/12/2026 14:00'})
        self.assertIn('pequena_reimpressao_07-12-2026_14-00.pdf', r.headers['Content-Disposition'])

    def test_planilha_fora_do_ar_nao_entrega_pdf(self):
        with mock.patch.object(fontes, 'etiquetas_geradas_registrar', side_effect=fontes.FonteIndisponivel('Não consegui falar com a planilha agora.')):
            r = self._gerar()
        self.assertEqual(r.status_code, 503)
        self.assertNotEqual(r.mimetype, 'application/pdf')

    def test_tudo_repetido_e_so_as_novas(self):
        self._gerar()
        r = self._gerar(pular=json.dumps([0, 1, 2, 3, 4]))
        self.assertEqual(r.status_code, 400)
        self.assertIn('já foram geradas', r.get_json()['error'])


def pdf_shopee_padrao(pedidos):
    """Etiqueta padrão da Shopee como sai do UpSeller (08/12/2026): página A4, etiqueta no canto de cima, o nome "Shopee" é
    desenho (não é texto), "Envio previsto", DANFE simplificado e NENHUM SKU."""
    doc = fitz.open()
    for sn in pedidos:
        pg = doc.new_page(width=595, height=842)
        pg.draw_rect(fitz.Rect(2, 2, 297, 405), width=0.8)
        for y, t in ((14, 'DESTINATARIO'), (28, 'Cliente de Teste'), (44, 'Rua Exemplo, 40, Centro'), (70, 'CEP: 01000-000'), (84, 'Pedido: ' + sn),
                     (120, 'MG2 -2'), (170, 'LMG-83'), (250, 'AGENCIA'), (290, 'BR260000000000Y'), (305, 'REMETENTE'), (315, 'Loja de Teste'),
                     (335, 'CNPJ 26120812345678'), (350, 'Envio previsto: 08/12/2026'), (362, 'DANFE SIMPLIFICADO - ETIQUETA'),
                     (375, '35261200000000000000550440000201661600955595')):
            pg.insert_text((14, y), t, fontsize=8)
    return doc.tobytes()


class TestCanceladas(unittest.TestCase):
    """Venda cancelada nunca sai; a que não deu para conferir só com autorização; duas gerações do mesmo PDF não passam juntas."""
    ENVIO = '48648402000'

    def setUp(self):
        TestRotas.setUp(self)

    _gerar = TestRotas._gerar

    def _situacao(self, valor):
        return mock.patch.object(app_mod, '_ler_situacao_ml', side_effect=lambda envios_, contas: {e: v for e in envios_ for v in [valor if e == self.ENVIO else 'ok'] if v})

    def test_cancelada_nao_sai_nem_com_autorizacao(self):
        with self._situacao('cancelada'):
            for campos in ({}, {'autorizado_por': 'Ana', 'motivo': 'quero assim mesmo'}):
                r = self._gerar(**campos)
                self.assertEqual(r.status_code, 409)
                d = r.get_json()
                self.assertEqual(([x['envio'] for x in d['canceladas']], d['repetidas']), ([self.ENVIO], []))
            self.assertEqual(self.planilha.linhas, [])
            pag = d['canceladas'][0]['pagina']
            r = self.c.post('/api/etiquetas/pequena', data={'arquivo': (io.BytesIO(self.pdf), 'etq.pdf')})
            self.assertEqual(r.status_code, 400)
            r = self._gerar(pular=json.dumps([pag]))                       # as outras saem
            self.assertEqual((r.status_code, len(self.planilha.linhas)), (200, 4))
            self.assertNotIn(self.ENVIO, {x['envio'] for x in self.planilha.linhas})

    def test_cancelada_que_ja_saiu_aparece_so_como_cancelada(self):
        self._gerar()
        with self._situacao('cancelada'):
            d = self._gerar().get_json()
        self.assertEqual((len(d['canceladas']), len(d['repetidas']), d['total']), (1, 4, 5))

    def test_nao_conferida_so_com_autorizacao(self):
        with self._situacao(''):
            d = self._gerar().get_json()
            self.assertEqual([(x['envio'], x['nao_conferida'], x.get('vezes')) for x in d['repetidas']], [(self.ENVIO, True, None)])
            r = self._gerar(autorizado_por='Ana', motivo='Conferi no ML')
        self.assertEqual(r.status_code, 200)
        self.assertIn('grande_07-12-2026', r.headers['Content-Disposition'])      # não é reimpressão
        por_envio = {x['envio']: (x['tipo'], x['autorizado_por']) for x in self.planilha.linhas}
        self.assertEqual((por_envio[self.ENVIO], por_envio['48648402001']), (('GERADA', 'Ana'), ('GERADA', '')))

    def test_shopee_cancelada_e_fora_do_ar(self):
        sn = '261208ABCD1234'
        e = {'pagina': 0, 'plataforma': 'SHOPEE', 'pedido': sn}
        with mock.patch.object(app_mod, '_ler_situacao_shopee', return_value={sn: 'cancelada'}):
            self.assertEqual(app_mod._situacoes([e]), {0: 'cancelada'})
        with mock.patch.object(app_mod, '_ler_situacao_shopee', return_value={}):
            self.assertEqual(app_mod._situacoes([e, {'pagina': 1, 'plataforma': 'TIKTOK'}, {'pagina': 2, 'plataforma': 'SHOPEE', 'pedido': ''}]), {0: 'nao_conferida', 1: 'sem_consulta', 2: 'sem_consulta'})
        with mock.patch.object(app_mod.shopee, 'detalhes', return_value={'A': {'order_status': 'IN_CANCEL'}, 'B': {'order_status': 'PROCESSED'}, 'C': {}}):
            self.assertEqual(app_mod.shopee.situacoes(['A', 'B', 'C']), {'A': 'cancelada', 'B': 'ok'})

    def test_leitura_da_tela_vale_e_vence(self):
        app_mod._guarda_situacao([{'envio': self.ENVIO, 'situacao': 'cancelada'}, {'envio': '48648402001', 'situacao': ''}])
        self.assertNotIn('48648402001', app_mod._SITUACAO)
        e = [{'pagina': 0, 'plataforma': 'ML', 'envio': self.ENVIO}]
        self.assertEqual(app_mod._situacoes(e), {0: 'cancelada'})
        app_mod._SITUACAO[self.ENVIO] = ('cancelada', app_mod.time.monotonic() - app_mod.SITUACAO_VALE_S - 1)
        self.assertEqual(app_mod._situacoes(e), {0: 'ok'})                 # venceu: leu de novo

    def test_duas_geracoes_ao_mesmo_tempo(self):
        from concurrent.futures import ThreadPoolExecutor
        import time
        with mock.patch.object(fontes, 'etiquetas_geradas_consultar', side_effect=lambda i: (self.planilha.consultar(i), time.sleep(.2))[0]):
            clientes = []
            for _ in range(2):
                c = app_mod.app.test_client()
                c.post('/login', data={'usuario': 'admin', 'senha': 'senha-de-teste'})
                clientes.append(c)
            with ThreadPoolExecutor(2) as ex:
                st = list(ex.map(lambda c: c.post('/api/etiquetas/gerar', data={'arquivo': (io.BytesIO(self.pdf), 'e.pdf')}).status_code, clientes))
        self.assertEqual((sorted(st), len(self.planilha.linhas)), ([200, 409], 5))

    def test_situacao_do_envio_no_ml(self):
        def ler(envio, pedidos, itens=()):
            resp = {'/shipments/9': envio, '/shipments/9/items': [{'order_id': i} for i in itens]}
            resp.update({'/orders/%s' % k: v for k, v in pedidos.items()})
            with mock.patch.object(etiquetas, '_get', side_effect=lambda tk, c: (resp.get(c.replace('900000000', '9')), '')):
                return etiquetas.info_envio_ml('900000000', {'ML19': 't'})['situacao']
        env, bom, mau = {'status': 'ready_to_ship', 'order_id': 1}, {'status': 'paid'}, {'status': 'cancelled'}
        self.assertEqual(ler(env, {1: bom}), 'ok')
        self.assertEqual(ler(dict(env, status='cancelled'), {1: bom}), 'cancelada')
        self.assertEqual(ler(env, {1: mau}, [1]), 'cancelada')
        self.assertEqual(ler(env, {1: mau, 2: bom}, [1, 2]), 'ok')            # só parte do carrinho foi cancelada
        self.assertEqual(ler(env, {1: mau, 2: dict(bom, shipping={'id': 7})}, [1, 2]), 'cancelada')
        self.assertEqual(ler(env, {1: mau}, [1, 2]), '')                      # não leu o pedido 2: não dá para afirmar
        self.assertEqual(ler(env, {}), '')


class TestShopeePadrao(unittest.TestCase):
    """Etiqueta da Shopee sem SKU no PDF: reconhece a Shopee pelo nº do pedido e usa os produtos buscados na loja."""
    SN1, SN2 = '261208AR01HTB5', '261208BX02KUC6'

    def setUp(self):
        tudo_de_pe(self)
        app_mod.app.config['TESTING'] = True
        self.c = app_mod.app.test_client()
        self.c.post('/login', data={'usuario': 'admin', 'senha': 'senha-de-teste'})
        self.pdf = pdf_shopee_padrao([self.SN1, self.SN2])
        self.extras = {'0': {'itens': [{'sku': 'K!T_DR£N0_C@M!S@_1OO_1O', 'variacao': '', 'descricao': 'Kit Drenagem', 'qtd': 1}], 'coleta_dt': '2026-12-08T23:59'},
                       '1': {'itens': [{'sku': '@CR_1O', 'variacao': 'Branco', 'descricao': 'Acrílico', 'qtd': 2}], 'coleta_dt': ''}}

    def test_reconhece_shopee_sem_a_palavra_no_texto(self):
        etqs = etiquetas.ler(self.pdf)
        self.assertEqual([(e['plataforma'], e['conta'], e['pedido'], e['itens']) for e in etqs], [('SHOPEE', 'Shopee', self.SN1, []), ('SHOPEE', 'Shopee', self.SN2, [])])
        self.assertEqual(etiquetas.pedido_shopee('CNPJ 26120812345678'), '')                 # só números e sem "Pedido:"
        self.assertEqual(etiquetas.pedido_shopee('CNPJ 26120812345678 Pedido:\n261208AR01HTB5'), self.SN1)
        self.assertEqual(etiquetas.plataforma('Envio: 48648402000 Despachar: sab 28/nov 261208AR01HTB5'), 'ML')

    def test_produtos_da_shopee_entram_e_reordenam(self):
        etqs = etiquetas.aplicar_extras(etiquetas.ler(self.pdf), self.extras)
        self.assertEqual([(e['seq'], e['pagina'], e['grupo'], e['itens'][0]['sku'], e['itens'][0]['qtd']) for e in etqs],
                         [(1, 1, 'ACR', 'ACR_10', 2), (2, 0, 'KIT', 'KIT_DRENO_CAMISA_100_10', 1)])
        self.assertEqual(etqs[1]['coleta'], 'ter 08/12 23:59')

    def test_item_invalido_nao_gera_etiqueta_pela_metade(self):
        x = {'0': {'itens': [{'sku': 'A', 'qtd': 1}, {'sku': 'B', 'qtd': 0}]}}
        self.assertTrue(all(not e['itens'] for e in etiquetas.aplicar_extras(etiquetas.ler(self.pdf), x)))

    def test_sku_do_pdf_manda(self):
        pdf = pdf_upseller([('SHOPEE', [('ACR_05 / Acrilico 5L', '', 1)]), ('ML', None)])
        x = {'0': {'itens': [{'sku': 'OUTRO', 'qtd': 9}]}}
        self.assertEqual([[i['sku'] for i in e['itens']] for e in etiquetas.aplicar_extras(etiquetas.ler(pdf), x)], [['ACR_05'], []])

    def test_rotas_ler_gerar_e_pequena(self):
        campos = lambda: {'arquivo': (io.BytesIO(self.pdf), 'e.pdf'), 'extras': json.dumps(self.extras)}
        d = self.c.post('/api/etiquetas/ler', data=campos()).get_json()
        self.assertEqual((d['resumo']['sem_sku'], [e['pagina'] for e in d['etiquetas']]), (0, [1, 0]))
        with mock.patch.object(fontes, 'etiquetas_geradas_consultar', return_value={}), mock.patch.object(fontes, 'etiquetas_geradas_registrar') as reg:
            r = self.c.post('/api/etiquetas/gerar', data=campos())
        self.assertEqual(r.status_code, 200)
        self.assertEqual([(x['pedido'], x['skus']) for x in reg.call_args[0][0]], [(self.SN2, 'ACR_10 x2'), (self.SN1, 'KIT_DRENO_CAMISA_100_10 x1')])
        doc = fitz.open(stream=r.data, filetype='pdf')
        self.assertIn('DRENO', doc[1].get_text()); self.assertNotIn('VEIO', doc[0].get_text() + doc[1].get_text())
        r = self.c.post('/api/etiquetas/pequena', data=campos())
        self.assertEqual(fitz.open(stream=r.data, filetype='pdf').page_count, 4)


def pdf_com_declaracao(casos, fonte_qtd=7, escreve_qtd=str, total=None, letra_qtd='hebo'):
    """Etiqueta padrão (sem rodapé de SKU) seguida da Declaração de Conteúdo do UpSeller, como no PDF real de 10/12/2026.
    casos: (tipo, up, rastreio, itens) com tipo 'ML'/'SHOPEE'/'PERSONALIZADA'; itens = [(sku_linha1, sku_linha2, desc, var, qtd)]."""
    doc = fitz.open()
    for tipo, up, rastreio, itens in casos:
        pg = doc.new_page(width=100 * MM, height=150 * MM)
        pg.insert_text((10, 10), '%s 10/12/2026 08:22:56' % up, fontsize=6)
        if tipo == 'ML':
            pg.insert_text((40, 30), 'VOA Commerce #2205189699', fontsize=6)
            pg.insert_text((40, 52), 'Envio: %s' % rastreio, fontsize=6)
            pg.insert_text((170, 75), 'Despachar: qui 10/dec, antes das 15:45 h', fontsize=6)
        elif tipo == 'SHOPEE':
            pg.insert_text((20, 60), 'Pedido: 261210FKFJG7DD', fontsize=8)
        else:
            pg.insert_text((40, 52), 'Envio: %s' % rastreio, fontsize=6)
            pg.insert_text((10, 372), 'SKU: 1; Total Items: 1; #%s; Deadline:10/12/2026' % up, fontsize=6.5)
            pg.insert_text((10, 380), '1. CERTO_01 / Produto', fontsize=6)
            pg.insert_text((250, 380), '*1', fontsize=6)
        d = doc.new_page(width=105 * MM, height=148 * MM)      # A6, como no PDF real
        d.insert_text((10, 10), '%s 10/12/2026 08:22:56' % up, fontsize=6)
        d.insert_text((68, 28), 'DECLARAÇÃO DE CONTEÚDO', fontsize=9)
        if rastreio:
            d.insert_text((68, 39), 'Código de Rastreamento: %s' % rastreio, fontsize=7)
        d.insert_text((11, 60), 'REMETENTE', fontsize=7)
        d.insert_text((11, 70), 'NOME: ' + ('EVOA Shopmix' if tipo == 'SHOPEE' else 'VOA Commerce ML'), fontsize=7)
        for x, t in ((11, 'Nº'), (26, 'SKU'), (86, 'DESCRIÇÃO'), (212, 'VARIAÇÃO'), (273, 'QTD')):
            d.insert_text((x, 102), t, fontsize=6)
        y = 114
        for k, (s1, s2, desc, var, q) in enumerate(itens, 1):
            d.insert_text((11, y), str(k), fontsize=7)
            d.insert_text((26, y), s1, fontsize=7)
            d.insert_text((26, y + 9), s2, fontsize=7)
            d.insert_text((86, y), desc, fontsize=7)
            d.insert_text((212, y), var, fontsize=7)
            t = escreve_qtd(q)
            d.insert_text((288 - fitz.get_text_length(t, fontname=letra_qtd, fontsize=fonte_qtd), y), t, fontsize=fonte_qtd, fontname=letra_qtd)
            y += 22
        d.insert_text((9, y + 4), '10-12-2026', fontsize=6)
        d.insert_text((238, y + 4), 'Total', fontsize=6)
        d.insert_text((284, y + 4), str(sum(i[4] for i in itens) if total is None else total), fontsize=6)
    return doc.tobytes()


DROP = lambda m, q=1: [('DROP_BP5', '0_%dm2' % m, 'Manta Bidim', 'Branco', q)]
CASOS_ELISSON = [('ML', 'UP2REA043505', '48725595158', DROP(10)), ('SHOPEE', 'UP2REA043915', 'BR264893912237Q', DROP(20, 2))]


class TestEtiquetasElisson(unittest.TestCase):
    """Aba Etiquetas Elisson: só entra etiqueta dele, não sai sem SKU, não repete e a planilha guarda a loja dele."""
    def setUp(self):
        app_mod.app.config['TESTING'] = True
        self.c = app_mod.app.test_client()
        self.assertEqual(self.c.post('/login', data={'usuario': 'admin', 'senha': 'senha-de-teste'}).status_code, 302)
        self.planilha, self.elisson = PlanilhaGeradas(), PlanilhaGeradas()
        for aba, pl in (('geradas', self.planilha), ('elisson', self.elisson)):
            for acao in ('consultar', 'registrar'):
                p = mock.patch.object(fontes, 'etiquetas_%s_%s' % (aba, acao), side_effect=getattr(pl, acao))
                p.start()
                self.addCleanup(p.stop)
        self.pdf = pdf_com_declaracao(CASOS_ELISSON)

    def _post(self, rota, pdf=None, **campos):
        return self.c.post(rota, data=dict(campos, arquivo=(io.BytesIO(pdf or self.pdf), 'etq.pdf'), impresso='09/12/2026 10:00'))

    def _ger(self, pdf=None, **campos):
        return self._post('/api/etiquetas-elisson/gerar', pdf, **campos)

    def test_pagina_e_menu(self):
        html = self.c.get('/etiquetas-elisson').get_data(as_text=True)
        self.assertIn('Permitir e preencher o SKU', html)
        self.assertIn('DROP_BP50_10m2,', html)
        outra = self.c.get('/etiquetas').get_data(as_text=True)
        self.assertIn('href="/etiquetas-elisson"', outra)
        self.assertNotIn('Permitir e preencher o SKU', outra)

    def test_grava_a_loja_dele_e_ignora_a_conta_da_tela(self):
        r = self._ger(extras=json.dumps({'0': {'conta': 'ML19', 'pedido': '2000016498025605'}}))
        self.assertEqual(r.status_code, 200)
        self.assertIn('elisson_grande_', r.headers['Content-Disposition'])
        self.assertEqual([(x['conta'], x['envio'], x['skus']) for x in self.elisson.linhas],
                         [('VOA Commerce ML', '48725595158', 'DROP_BP50_10m2 x1'), ('EVOA Shopmix', 'BR264893912237Q', 'DROP_BP50_20m2 x2')])
        self.assertEqual(self.planilha.linhas, [])

    def test_recusa_etiqueta_nossa_mesmo_misturada(self):
        nossa = pdf_upseller(CASOS[:1])
        doc = fitz.open(stream=self.pdf, filetype='pdf')
        doc.insert_pdf(fitz.open(stream=nossa, filetype='pdf'))
        for pdf in (nossa, doc.tobytes()):
            for rota, campos in (('/api/etiquetas-elisson/gerar', {}), ('/api/etiquetas/ler', {'prefixo': 'elisson'}), ('/api/etiquetas/pequena', {'prefixo': 'elisson'})):
                r = self._post(rota, pdf, **campos)
                self.assertEqual(r.status_code, 400)
                self.assertIn('UP51A', r.get_json()['error'])
        self.assertEqual(self.elisson.linhas, [])

    def test_nossa_aba_recusa_etiqueta_dele(self):
        for rota in ('/api/etiquetas/ler', '/api/etiquetas/gerar', '/api/etiquetas/pequena'):
            r = self._post(rota)
            self.assertEqual(r.status_code, 400)
            self.assertIn('aba Etiquetas Elisson', r.get_json()['error'])
        self.assertEqual(self.planilha.linhas, [])

    def test_sem_sku_ou_sku_de_fora_nao_sai(self):
        casos = [CASOS_ELISSON[0], ('ML', 'UP2REA043600', '48725590000', []), ('ML', 'UP2REA043601', '48725590001', [('OUTRA_', 'COISA', 'x', '', 1)])]
        pdf = pdf_com_declaracao(casos)
        r = self._ger(pdf)
        self.assertEqual(r.status_code, 400)
        self.assertIn('sem SKU certo', r.get_json()['error'])
        self.assertEqual(self._post('/api/etiquetas/pequena', pdf, prefixo='elisson').status_code, 400)
        self.assertEqual(self._ger(pdf, pular='[2, 4]').status_code, 200)            # a certa sai
        self.assertEqual(len(self.elisson.linhas), 1)

    def test_todo_sku_com_drop_sai_e_vai_para_a_planilha(self):
        casos = [('ML', 'UP2REA0440%02d' % k, '488000000%02d' % k, [(a, b, 'Manta', 'Branco', q)])
                 for k, (a, b, q) in enumerate([('DROP-BP5', '0-10m2', 1), ('DROP_VP5', '0_30', 2), ('DROP_TE', 'LA_5m', 3), ('BP50_', '10m2', 1)])]
        pdf = pdf_com_declaracao(casos)
        r = self._ger(pdf)
        self.assertEqual(r.status_code, 400)
        self.assertIn('sem a palavra DROP', r.get_json()['error'])
        r = self._ger(pdf, pular='[6]')                                             # só a que não tem DROP fica de fora
        self.assertEqual((r.status_code, fitz.open(stream=r.data, filetype='pdf').page_count), (200, 3))
        self.assertEqual(sorted((x['skus'], x['qtd']) for x in self.elisson.linhas),
                         [('DROP_BP50_10m2 x1', 1), ('DROP_TELA_5m x3', 3), ('DROP_VP50_30m2 x2', 2)])

    def test_sku_manual_so_da_lista_e_com_nome(self):
        pdf = pdf_com_declaracao([('ML', 'UP2REA043600', '48725590000', [])])
        certo = {'itens': [{'sku': 'DROP_VP50_30m2', 'qtd': 2}], 'quem': 'Maria'}
        for ruim in ({**certo, 'quem': ''}, {**certo, 'itens': [{'sku': 'ACR_05', 'qtd': 1}]}, {**certo, 'itens': [{'sku': 'DROP_VP50_30m2', 'qtd': 0}]}, {**certo, 'itens': []}, 'x'):
            self.assertEqual(self._ger(pdf, manuais=json.dumps({'0': ruim})).status_code, 400)
        self.assertEqual(self._ger(pdf, manuais=json.dumps({'0': certo})).status_code, 200)
        self.assertEqual(self.elisson.linhas[0]['skus'], 'DROP_VP50_30m2 x2 [SKU manual: Maria]')
        self.assertEqual(self.elisson.linhas[0]['qtd'], 2)

    def test_sku_manual_nao_troca_o_que_veio_certo(self):
        self._ger(manuais=json.dumps({'0': {'itens': [{'sku': 'DROP_VP50_5m2', 'qtd': 1}], 'quem': 'Maria'}}))
        self.assertEqual(self.elisson.linhas[0]['skus'], 'DROP_BP50_10m2 x1')
        self.assertEqual(self.elisson.linhas[0]['qtd'], 1)

    def test_mesma_etiqueta_duas_vezes_no_pdf_sai_uma(self):
        pdf = pdf_com_declaracao(CASOS_ELISSON + CASOS_ELISSON[:1])
        self.assertEqual(self._post('/api/etiquetas/ler', pdf, prefixo='elisson').get_json()['copias'], [4])
        self.assertEqual(self._ger(pdf).status_code, 200)
        self.assertEqual(len(self.elisson.linhas), 2)

    def test_reimpressao_grava_quem_reimprimiu_e_quem_autorizou(self):
        self._ger()
        self.assertEqual(self._ger().status_code, 409)
        self.assertEqual(self._ger(autorizado_por='Maria', motivo='rasgou').status_code, 409)     # falta quem reimprime
        self.assertEqual(len(self.elisson.linhas), 2)
        r = self._ger(autorizado_por='Maria Souza', motivo='rasgou na impressora', reimpresso_por='Elisson')
        self.assertEqual((r.status_code, r.headers['X-Etiquetas-Reimpressas']), (200, '2'))
        self.assertTrue(all(x['tipo'] == 'REIMPRESSAO' and x['reimpresso_por'] == 'Elisson' and x['autorizado_por'] == 'Maria Souza' for x in self.elisson.linhas[2:]))


class TestRegrasElisson(unittest.TestCase):
    def test_de_quem_e(self):
        nf = '35261258783900000132550010000282441240888697'
        self.assertEqual(elisson.por_que_nao_e_dele(elisson.sinais('UP2REA043505 10/12/2026')), '')
        self.assertEqual(elisson.por_que_nao_e_dele(elisson.sinais('Pedido\n' + nf)), '')                       # sem nº do UpSeller, vale a nota dele
        for t in ('', 'Pedido: 261210FHNS7WY9', 'UP51AX070059\nEVOA Shopmix', 'UP2REA043505\nMOGICOR DISTRIBUIDORA LTD #1259113738',
                  nf.replace('58783900000132', '44980935000157')):
            self.assertNotEqual(elisson.por_que_nao_e_dele(elisson.sinais(t)), '', t)

    def test_loja_voa_prova_que_e_dele(self):
        dele = lambda t: elisson.por_que_nao_e_dele(elisson.sinais(t)) == ''
        for t in ('VOA Commerce #2205189699', 'VOA Telhados #2999999999', 'REMETENTE\nNOME: VOA Commerce Nova\n', 'REMETENTE\nNOME: E-VOA Casa\n', 'REMETENTE\nNOME: EVOA Outra\n'):
            self.assertTrue(dele(t), t)
        for t in ('DESTINATÁRIO\nNOME: Voa Alto Ltda\n', 'Rua Voa Passarinho 10', 'REMETENTE\nNOME: Provoa Tintas\n', 'REMETENTE\nNOME: Loja Qualquer\n',
                  'UP51AX070059\nREMETENTE\nNOME: VOA Commerce ML\n', 'VOA Commerce #2205189699\nMOGICOR #1259113738'):
            self.assertFalse(dele(t), t)

    def test_loja(self):
        def loja(t, plat='ML'):
            return elisson.loja({'sinais': elisson.sinais(t), 'plataforma': plat})
        self.assertEqual(loja('VOA Commerce #2205189699'), 'VOA Commerce ML')
        self.assertEqual(loja('E-VOA Shopmix'), 'EVOA Shopmix')
        self.assertEqual(loja('VOA Commerce\nREMETENTE\nNOME: VOA Commerce Shop\n', 'SHOPEE'), 'VOA Commerce Shop')   # a declaração manda
        self.assertEqual(loja('REMETENTE\nNOME: Loja Nova do Elisson Ltda\n'), 'Loja Nova do Elisson'[:20])
        self.assertEqual(loja('UP2REA043505', 'SHOPEE'), 'Elisson Shopee')

    def test_sku(self):
        for s, certo in (('DROP_BP50_10m2', 'DROP_BP50_10m2'), ('DROP_BP50 80 m2', 'DROP_BP50_80m2'), ('DROP_BP5080 m2', 'DROP_BP50_80m2'), ('DROP_VP50-1,5_150m2', 'DROP_VP50_150m2'),
                         ('DROP-BP50-10m2', 'DROP_BP50_10m2'), ('DROP_BP50_10', 'DROP_BP50_10m2'), ('drop bp50 100', 'DROP_BP50_100m2'),
                         ('DROP_BP50_37', 'DROP_BP50_37'), ('DROP_BP60_10m2', 'DROP_BP60_10m2'), ('KIT DROP TELA', 'KIT DROP TELA'),
                         ('BP50_10m2', ''), ('VP50 80 m2', ''), ('', '')):
            self.assertEqual(elisson.sku_certo(s), certo)
        self.assertEqual(elisson.sku_certo(etiquetas.sku_legivel('DR0P_VP5O-1,5_15Om2')), 'DROP_VP50_150m2')
        self.assertEqual(len(elisson.SKUS), 25)


class TestDeclaracaoDeConteudo(unittest.TestCase):
    """Etiqueta padrão do ML/Shopee + Declaração de Conteúdo (aba Etiquetas Elisson): o SKU vem da declaração."""

    def setUp(self):
        self.pdf = pdf_com_declaracao([
            ('ML', 'UP2REA043505', '48725595158', [('DROP_BP5', '0_10m2', 'Manta Bidim Vp50', 'Branco', 1)]),
            ('SHOPEE', 'UP2REA043915', '', [('DROP_BP5', '0_20m2', 'Manta', 'Branco', 2), ('ACR_0', '5', 'Acrilico', '', 12)]),
            ('PERSONALIZADA', 'UP2REA043999', '48700000001', [('OUTRO', '_SKU', 'X', '', 1)]),
        ])
        self.etqs = etiquetas.ler(self.pdf)

    def test_declaracoes_saem_da_lista(self):
        self.assertEqual(sorted(e['pagina'] for e in self.etqs), [0, 2, 4])
        self.assertEqual(etiquetas.resumo(self.etqs)['sem_sku'], 0)

    def test_sku_quebrado_em_duas_linhas_e_varios_produtos(self):
        ml = next(e for e in self.etqs if e['pagina'] == 0)
        self.assertEqual([(i['sku'], i['qtd'], i['variacao']) for i in ml['itens']], [('DROP_BP50_10m2', 1, 'Branco')])
        self.assertEqual((ml['envio'], ml['grupo'], ml['total_itens']), ('48725595158', 'DROP', 1))
        sh = next(e for e in self.etqs if e['pagina'] == 2)
        self.assertEqual([(i['sku'], i['qtd']) for i in sh['itens']], [('DROP_BP50_20m2', 2), ('ACR_05', 12)])
        self.assertEqual(sh['total_itens'], 14)

    def test_quantidade_maior_que_1_em_letra_grande_ou_com_x(self):
        """14/12/2026: só as 2 vendas com mais de uma unidade ficaram sem etiqueta (UP2REA044057 x3 e UP2REA044210 x2)."""
        casos = [('ML', 'UP2REA044057', '48800000000', DROP(10, 3)), ('SHOPEE', 'UP2REA044210', 'BR260000000000A', DROP(5, 2))]
        for fonte in (7, 9, 14, 18):
            for escreve in (str, 'x{}'.format, '*{}'.format, '( *{} )'.format, '{}.0'.format):
                boas, fora, _ = elisson.preparar(etiquetas.ler(pdf_com_declaracao(casos, fonte, escreve)))
                self.assertEqual(([(elisson.texto_skus(e), e['falta_sku']) for e in boas], fora),
                                 ([('DROP_BP50_10m2 x3', ''), ('DROP_BP50_5m2 x2', '')], []), (fonte, escreve(2)))

    def test_quantidade_com_parenteses_largos_do_upseller(self):
        """PDF real de 16/12/2026 (UP2REA044057): a quantidade 3 vem como '（3）', com parênteses U+FF08/U+FF09."""
        for q in (2, 3, 12, 100):
            pdf = pdf_com_declaracao([('ML', 'UP2REA044057', '48802907875', DROP(10, q))], 9, '\uff08{}\uff09'.format, letra_qtd='china-s')
            self.assertIn('\uff08%d\uff09' % q, fitz.open(stream=pdf, filetype='pdf')[1].get_text())
            boas, _, _ = elisson.preparar(etiquetas.ler(pdf))
            self.assertEqual([(elisson.texto_skus(e), elisson.quantidade(e), e['falta_sku']) for e in boas], [('DROP_BP50_10m2 x%d' % q, q, '')])

    def test_sku_com_espacos_quebrado_em_duas_linhas(self):
        """16/12/2026: UP2REA044388, SKU 'DROP_BP50 80 m2', foi barrada porque a leitura perdia os espaços."""
        for s1, s2 in (('DROP_BP5', '0 80 m2'), ('DROP_BP50', '80 m2'), ('DROP_BP50 80', 'm2')):
            boas, _, _ = elisson.preparar(etiquetas.ler(pdf_com_declaracao([('ML', 'UP2REA044388', '48850001798', [(s1, s2, 'Bidim 80m2', 'Branco', 1)])])))
            self.assertEqual([(elisson.texto_skus(e), e['falta_sku']) for e in boas], [('DROP_BP50_80m2 x1', '')], (s1, s2))

    def test_pdf_sem_declaracao_diz_o_que_fazer(self):
        doc = fitz.open(stream=pdf_com_declaracao(CASOS_ELISSON), filetype='pdf')
        doc.select([0, 2])
        boas, _, _ = elisson.preparar(etiquetas.ler(doc.tobytes()))
        self.assertTrue(len(boas) == 2 and all('sem a Declaração de Conteúdo' in e['falta_sku'] for e in boas))
        boas, _, _ = elisson.preparar(etiquetas.ler(pdf_com_declaracao([('ML', 'UP2REA043600', '48725590000', [])])))
        self.assertIn('não deu para ler', boas[0]['falta_sku'])

    def test_quantidade_que_nao_bate_com_o_total_para(self):
        casos = [('ML', 'UP2REA044057', '48800000000', DROP(10, 3) + DROP(5, 2))]
        ler = lambda **k: etiquetas.ler(pdf_com_declaracao(casos, **k))[0]['itens']
        self.assertEqual([i['qtd'] for i in ler()], [3, 2])
        self.assertEqual([i['qtd'] for i in ler(total=2)], [3, 2])          # "Total" contando produtos, não unidades
        self.assertEqual(ler(total=7), [])
        self.assertEqual(ler(escreve_qtd=lambda q: '-' if q == 2 else str(q)), [])   # um produto sem quantidade

    def test_sku_da_propria_etiqueta_manda(self):
        e = next(e for e in self.etqs if e['pagina'] == 4)
        self.assertEqual([i['sku'] for i in e['itens']], ['CERTO_01'])

    def test_gera_uma_etiqueta_por_pedido(self):
        out = etiquetas.gerar(self.pdf, self.etqs, impresso='10/12/2026 08:24')
        doc = fitz.open(stream=out, filetype='pdf')
        self.assertEqual(doc.page_count, 3)
        self.assertIn('DROP', doc[0].get_text())


class TestEtiquetaManta(unittest.TestCase):
    """Etiqueta da metragem da manta geotêxtil, dentro do PDF grande, logo depois da etiqueta do pedido."""

    @staticmethod
    def _item(sku, qtd=1):
        return {'sku_original': sku, 'sku': etiquetas.sku_legivel(sku), 'variacao': '', 'descricao': '', 'qtd': qtd}

    def _paginas(self, casos, **kw):
        pdf = pdf_upseller(casos)
        out = etiquetas.gerar(pdf, etiquetas.ler(pdf), impresso='11/12/2026 09:00', **kw)
        doc = fitz.open(stream=out, filetype='pdf')
        return doc, [re.sub(r'\s+', ' ', p.get_text()) for p in doc]

    def test_medidas_do_sku(self):
        for sku, esperado in (('G£02,15_17Om2', (2.15, 170)), ('G£02,3_7Om2', (2.3, 70)), ('G£02,3O_1OOm2', (2.3, 100)), ('G£02,15_35m2', (2.15, 35)),
                              ('G£02', None), ('G£04,3_1Om2', None), ('G£02,15_Om2', None), ('G£02,15_1Om2_2un', None), ('K!T_DR£N0_C@M!S@_1OO_1O', None)):
            self.assertEqual(etiquetas.medidas_manta(etiquetas.sku_legivel(sku)), esperado, sku)

    def test_sai_logo_depois_do_pedido_e_so_para_manta(self):
        doc, t = self._paginas([('ML', [('ACR_05 / Acrilico', '', 1)]), ('ML', [('GEO2,15_1OOm2 / Geotextil', '', 1)]), ('ML', [('VP40_5m2 / Vp', '', 1)])])
        self.assertEqual(doc.page_count, 4)
        self.assertEqual([i for i, x in enumerate(t) if 'ATENÇÃO' in x], [2])
        self.assertIn('Nº 2/3', t[1])                    # a etiqueta da manta não entra na numeração
        for trecho in ('Você comprou: 100 m²', '2,15 m', '100 m² ÷ 2,15 m = 46,51 m', 'você comprou 46,51 m de comprimento',
                       'total linear = 46,51 m × 2,15 m = 100 m²', '48648402001', '11/12/2026', 'trena'):
            self.assertIn(trecho, t[2])
        self.assertTrue(all((round(p.rect.width), round(p.rect.height)) == (283, 425) for p in doc))

    def test_kit_nao_soma_a_metragem(self):
        _, t = self._paginas([('ML', [('GEO2,15_1OOm2 / Geotextil', '', 2)])])
        self.assertIn('Você comprou: 2 × 100 m²', t[1])
        self.assertIn('KIT 2 UNIDADES · CADA UMA COM', t[1])
        self.assertIn('cada uma: 46,51 m × 2,15 m = 100 m²', t[1])
        self.assertNotIn('93,02', t[1])
        self.assertNotIn('200 m²', t[1])

    def test_duas_medidas_na_mesma_etiqueta_e_tres_em_duas(self):
        a, b, c = ('GEO2,15_1OOm2 / G', '', 2), ('GEO2,3_7Om2 / G', '', 1), ('GEO2,15_35m2 / G', '', 1)
        doc, t = self._paginas([('ML', [a, b])])
        self.assertEqual(doc.page_count, 2)
        for trecho in ('MANTA 1: 2 × 100 m² · largura 2,15 m', 'MANTA 2: 70 m² · largura 2,30 m', '30,43 m'):
            self.assertIn(trecho, t[1])
        doc, t = self._paginas([('ML', [a, b, c])])
        self.assertEqual(doc.page_count, 3)
        self.assertIn('ETIQUETA 1/2', t[1])
        self.assertIn('ETIQUETA 2/2', t[2])
        self.assertIn('MANTA 3: 35 m²', t[2])

    def test_mesma_medida_em_duas_linhas_vira_kit(self):
        mantas, fora = etiquetas.mantas_do_pedido({'itens': [self._item('G£02,15_5Om2'), self._item('GEO2,15_50m2', 2)]})
        self.assertEqual((mantas, fora), ([{'larg': 2.15, 'm2': 50.0, 'qtd': 3}], []))

    def test_sku_fora_do_padrao_avisa_e_nao_sai(self):
        e = {'itens': [self._item('G£02,15_5Om2'), self._item('G£04,3_5Om2')]}
        self.assertEqual(etiquetas.mantas_do_pedido(e), ([], ['GEO4,3_50m2']))
        r = etiquetas.resumo([e])
        self.assertEqual((r['mantas'], r['manta_fora']), (0, ['GEO4,3_50m2']))

    def test_numero_grande_cabe_numa_linha(self):
        doc, t = self._paginas([('ML', [('GEO2,15_12345,55m2 / G', '', 12)])])
        self.assertIn('12.345,55 m² ÷ 2,15 m = 5.742,12 m', t[1])
        for w in doc[1].get_text('words'):
            self.assertTrue(w[0] >= 4 * MM - 1 and w[2] <= 96 * MM + 1, w)


class TestSkuDoPedidoML(unittest.TestCase):
    """UpSeller imprimiu a etiqueta do ML sem SKU (30/12/2026, Chuva de Prata): o site completa com o SKU do pedido no ML."""
    SKU = 'K0R@T0N£_BO86_!MP£R_B@_SVNL_2OKG_CHUV@_D£_PR@T@'

    def pedido(self, n=1, q=1):
        it = {'item': {'seller_sku': self.SKU, 'title': 'Tinta Suvinil 18kg'}, 'quantity': q}
        return {'order_items': [it] * n}

    def test_itens_do_pedido_so_com_um_produto(self):
        self.assertEqual(etiquetas.itens_do_pedido_ml(self.pedido())[0]['sku'], self.SKU)
        self.assertEqual(etiquetas.itens_do_pedido_ml(self.pedido(2)), [])
        self.assertEqual(etiquetas.itens_do_pedido_ml(None), [])
        self.assertEqual(etiquetas.itens_do_pedido_ml({'order_items': [{'item': {}, 'quantity': 1}]}), [])

    def test_completa_etiqueta_sem_produto_e_com_produto_sem_sku(self):
        itens = etiquetas.itens_do_pedido_ml(self.pedido())
        e = {'plataforma': 'ML', 'itens': []}
        self.assertTrue(etiquetas._completar_sku_ml(e, itens))
        self.assertEqual((e['itens'][0]['sku'], e['grupo']), ('KORATONE_BO86_IMPER_BA_SVNL_20KG_CHUVA_DE_PRATA', 'KORATONE'))
        vazio = {'plataforma': 'ML', 'itens': [{'sku_original': '', 'sku': '(sem SKU)', 'variacao': 'Fosco', 'descricao': '', 'qtd': 1}]}
        self.assertTrue(etiquetas._completar_sku_ml(vazio, itens))
        self.assertEqual((vazio['itens'][0]['sku'], vazio['itens'][0]['variacao']), ('KORATONE_BO86_IMPER_BA_SVNL_20KG_CHUVA_DE_PRATA', 'Fosco'))

    def test_nunca_troca_sku_do_pdf_nem_quantidade_diferente(self):
        itens = etiquetas.itens_do_pedido_ml(self.pedido())
        com_sku = {'plataforma': 'ML', 'itens': [{'sku_original': 'ACR_05', 'sku': 'ACR_05', 'qtd': 1}]}
        self.assertFalse(etiquetas._completar_sku_ml(com_sku, itens))
        self.assertEqual(com_sku['itens'][0]['sku'], 'ACR_05')
        outra_qtd = {'plataforma': 'ML', 'itens': [{'sku_original': '', 'sku': '(sem SKU)', 'qtd': 2}]}
        self.assertFalse(etiquetas._completar_sku_ml(outra_qtd, itens))

    def test_aplicar_extras_so_no_ml(self):
        pdf = pdf_upseller([('ML', None)])
        itens = etiquetas.itens_do_pedido_ml(self.pedido())
        etqs = etiquetas.aplicar_extras(etiquetas.ler(pdf), {'0': {'conta': 'ML19', 'itens': itens}})
        self.assertEqual([i['qtd'] for i in etqs[0]['itens']], [1])
        self.assertTrue(etqs[0]['itens'][0]['sku'].startswith('KORATONE'))


if __name__ == '__main__':
    unittest.main()
