"""Expedição Mogilar — painel de rotina de envios e vendas.

Primeira aba: Envios Full (planejamento de envios ao Fulfillment do Mercado Livre).
Todo o processamento é feito a partir dos arquivos enviados pela pessoa; nada é gravado no servidor
e nada é alterado no Mercado Livre.
"""
from concurrent.futures import ThreadPoolExecutor
import base64
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta
from io import BytesIO
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import check_password_hash

import banco
import envios
import etiquetas
import aprendizado
import conhecimento
import divididas
import elisson
import espelho
import expedicao
import fontes
import precos
import registro
import reputacao
import shopee
import skus
import anuncios
import perguntas
import sugestao
import vendas

log = logging.getLogger('expedicao')
FUSO = ZoneInfo('America/Sao_Paulo')

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get('EXP_SECRET_KEY') or None,
    MAX_CONTENT_LENGTH=40 * 1024 * 1024,        # o PDF de etiquetas do UpSeller pode ser grande
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=bool(os.environ.get('RENDER')),
    PERMANENT_SESSION_LIFETIME=60 * 60 * 12,
    JSON_AS_ASCII=False,
)
USUARIO = os.environ.get('EXP_LOGIN_USER', '')
SENHA_HASH = os.environ.get('EXP_LOGIN_PASSWORD_HASH', '')
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
ABAS = [('envios', 'Envios Full', True), ('candidatos', 'Candidatos ao Full', True), ('vendas', 'Vendas do dia', True), ('vendas-ml', 'Vendas Mercado Livre', True), ('expedicao', 'Expedição ML', True), ('bipar', 'Bipar etiqueta', True), ('skus', 'Trocar SKU', True), ('perguntas', 'Perguntas', True), ('etiquetas', 'Etiquetas UpSeller', True), ('etiquetas-elisson', 'Etiquetas Elisson', True), ('reputacao', 'Reputação', True)]


def _configurado():
    return bool(app.config['SECRET_KEY'] and USUARIO and SENHA_HASH)


@app.after_request
def _cabecalhos(resp):
    resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
    resp.headers.setdefault('X-Frame-Options', 'DENY')
    resp.headers.setdefault('Referrer-Policy', 'same-origin')
    resp.headers.setdefault('Content-Security-Policy',
                            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://http2.mlstatic.com; frame-ancestors 'none'")
    if request.path.startswith('/api/') or request.path in ('/login', '/envios'):
        resp.headers['Cache-Control'] = 'no-store'
    return resp


def _mesma_origem():
    origem = request.headers.get('Origin')
    if not origem:
        return True
    return urlparse(origem).netloc == request.host


@app.before_request
def _exigir_login():
    if request.endpoint in ('saude', 'static'):
        return None
    if not _configurado():
        return ('Painel ainda não configurado: defina EXP_SECRET_KEY, EXP_LOGIN_USER e EXP_LOGIN_PASSWORD_HASH.', 503)
    if request.method == 'POST' and not _mesma_origem():
        return jsonify(ok=False, error='Origem não permitida'), 403
    if request.endpoint in ('login', 'sair'):
        return None
    if not session.get('ok'):
        if request.path.startswith('/api/'):
            return jsonify(ok=False, error='Sessão expirada. Entre de novo.'), 401
        return redirect(url_for('login'))
    return None


@app.get('/saude')
def saude():
    return 'ok'


@app.route('/login', methods=['GET', 'POST'])
def login():
    erro = ''
    if request.method == 'POST':
        usuario = request.form.get('usuario', '')
        senha = request.form.get('senha', '')
        if usuario == USUARIO and check_password_hash(SENHA_HASH, senha):
            session.clear()
            session['ok'] = True
            session.permanent = True
            return redirect(url_for('envios_pagina'))
        erro = 'Usuário ou senha incorretos.'
    return render_template('login.html', erro=erro), (401 if erro else 200)


@app.get('/sair')
def sair():
    session.clear()
    return redirect(url_for('login'))


@app.get('/')
def inicio():
    return redirect(url_for('envios_pagina'))


@app.get('/envios')
def envios_pagina():
    return render_template('envios.html', abas=ABAS, ativa='envios', padrao=envios.PADRAO)


@app.get('/candidatos')
def candidatos_pagina():
    return render_template('candidatos.html', abas=ABAS, ativa='candidatos')


@app.get('/skus')
def skus_pagina():
    return render_template('skus.html', abas=ABAS, ativa='skus', confirmacao=skus.CONFIRMACAO)


@app.get('/perguntas')
def perguntas_pagina():
    return render_template('perguntas.html', abas=ABAS, ativa='perguntas', confirmacao=perguntas.CONFIRMACAO, max_texto=perguntas.MAX_TEXTO, ia_ligada=bool(sugestao.chave_ia()), conhecimento_ligado=conhecimento.configurado())


@app.get('/etiquetas')
def etiquetas_pagina():
    return render_template('etiquetas.html', abas=ABAS, ativa='etiquetas', max_paginas=etiquetas.MAX_PAGINAS, elisson=False)


@app.get('/etiquetas-elisson')
def etiquetas_elisson_pagina():
    return render_template('etiquetas.html', abas=ABAS, ativa='etiquetas-elisson', max_paginas=etiquetas.MAX_PAGINAS, elisson=True, skus_elisson=elisson.SKUS)


@app.get('/reputacao')
def reputacao_pagina():
    return render_template('reputacao.html', abas=ABAS, ativa='reputacao')


@app.post('/api/reputacao/ler')
def api_reputacao_ler():
    """SOMENTE LEITURA: reputação das contas ML19 e ML44 e da loja da Shopee."""
    try:
        c = request.get_json(silent=True) or {}
        return jsonify(ok=True, **reputacao.ler(forcar=c.get('forcar') is True))
    except Exception as exc:
        return _erro_leitura(exc)


@app.get('/vendas')
def vendas_pagina():
    return _tela_vendas('vendas')


@app.get('/vendas-ml')
def vendas_ml_pagina():
    """Mesma tela da Vendas do dia, só com ML19 e ML44 e sem nada do UpSeller: botões "Atrasadas. Enviar" e "Próximos dias"."""
    return _tela_vendas('vendas-ml')


def _tela_vendas(ativa):
    return render_template('vendas.html', abas=ABAS, ativa=ativa, direto=ativa == 'vendas-ml', padrao=vendas.PADRAO, hoje=datetime.now(FUSO).strftime('%Y-%m-%d'),
                           aviso_auto=_aviso_auto(), aviso_modelo=divididas.MODELO, aviso_confirmacao=divididas.CONFIRMACAO)


def _aviso_auto():
    """EXP_AVISO_PACOTES_AUTO=1 no Render: a tela manda sozinha o aviso de "venda dividida em pacotes" ao terminar a busca."""
    return os.getenv('EXP_AVISO_PACOTES_AUTO', '').strip() == '1'


def _erro(exc):
    if isinstance(exc, envios.ArquivoInvalido):
        return jsonify(ok=False, error=str(exc)), 400
    log.exception('Falha inesperada')
    return jsonify(ok=False, error='Algo deu errado ao processar. Confira o arquivo e tente de novo.'), 500


def _arquivo(campo):
    f = request.files.get(campo)
    if not f or not f.filename:
        raise envios.ArquivoInvalido('Escolha o arquivo.')
    if not f.filename.lower().endswith(('.xlsx', '.xlsm')):
        raise envios.ArquivoInvalido('O arquivo precisa ser Excel (.xlsx). Se for do Google Planilhas: Arquivo > Fazer download > Excel.')
    dados = f.read()
    if not dados.startswith(b'PK'):
        raise envios.ArquivoInvalido('Este arquivo não é um Excel (.xlsx) válido.')
    return BytesIO(dados), f.filename


def _params_form():
    return envios.validar_parametros({k: request.form.get(k) for k in envios.PADRAO})


def _erro_leitura(exc):
    """Para as telas só de leitura (Perguntas): erro inesperado mostra o tipo e o motivo, para dar para corrigir."""
    if isinstance(exc, (envios.ArquivoInvalido, fontes.FonteIndisponivel)):
        return _erro_fonte(exc)
    log.exception('Falha inesperada (leitura)')
    return jsonify(ok=False, error='Erro inesperado ao ler do Mercado Livre (%s: %s). Clique em Atualizar; se repetir, me mande esta mensagem.' % (type(exc).__name__, str(exc)[:120])), 500


def _erro_fonte(exc):
    if isinstance(exc, fontes.FonteIndisponivel):
        return jsonify(ok=False, error=str(exc)), 503
    return _erro(exc)


def _pdf_etiquetas():
    f = request.files.get('arquivo')
    if not f or not f.filename:
        raise envios.ArquivoInvalido('Escolha o PDF de etiquetas baixado do UpSeller.')
    dados = f.read()
    if not dados:
        raise envios.ArquivoInvalido('O arquivo está vazio.')
    return dados


def _erro_etiquetas(exc):
    if isinstance(exc, etiquetas.PdfInvalido):
        return jsonify(ok=False, error=str(exc)), 400
    return _erro_fonte(exc)


@app.post('/api/etiquetas/ler')
def api_etiquetas_ler():
    """Lê o PDF do UpSeller: uma etiqueta por página, com SKUs e quantidades do rodapé. Nada é gravado.
    Com `extras` (os produtos achados na Shopee), devolve a lista já completa e na ordem em que o PDF vai sair."""
    try:
        etqs, copias = _ler_etiquetas(_pdf_etiquetas())
        return jsonify(ok=True, etiquetas=etqs, resumo=etiquetas.resumo(etqs), copias=copias)
    except Exception as exc:
        return _erro_etiquetas(exc)


MAX_PEDIDOS_SHOPEE_ETIQUETA = 50


@app.post('/api/etiquetas/shopee')
def api_etiquetas_shopee():
    """Produtos (SKU e quantidade) e prazo dos pedidos da Shopee cuja etiqueta veio sem SKU. SOMENTE LEITURA."""
    try:
        c = request.get_json(silent=True) or {}
        lista = c.get('pedidos')
        if not isinstance(lista, list) or not 1 <= len(lista) <= MAX_PEDIDOS_SHOPEE_ETIQUETA or not all(shopee.numero_valido(x) for x in lista):
            raise envios.ArquivoInvalido('Envie de 1 a %d números de pedido da Shopee.' % MAX_PEDIDOS_SHOPEE_ETIQUETA)
        return jsonify(ok=True, somente_leitura=True, info=shopee.itens_etiqueta(list(dict.fromkeys(str(x).strip().upper() for x in lista))))
    except Exception as exc:
        return _erro_etiquetas(exc)


MAX_ENVIOS_ETIQUETA = 20


@app.post('/api/etiquetas/ml')
def api_etiquetas_ml():
    """Para cada nº de envio do Mercado Livre: de qual conta é, o nº da venda e o prazo de despacho. SOMENTE LEITURA."""
    try:
        c = request.get_json(silent=True) or {}
        lista = [str(x) for x in (c.get('envios') or []) if etiquetas._RE_NUM.match(str(x))][:MAX_ENVIOS_ETIQUETA]
        provavel = c.get('contas') if isinstance(c.get('contas'), dict) else {}      # conta lida na etiqueta: tenta ela primeiro
        if not lista:
            raise envios.ArquivoInvalido('Nenhum nº de envio do Mercado Livre.')
        tokens, avisos = {}, []
        for conta in fontes.CONTAS:
            try:
                tokens[conta] = fontes.token(conta)
            except Exception as exc:
                avisos.append(str(exc))
        if not tokens:
            raise fontes.FonteIndisponivel(avisos[0] if avisos else 'Sem acesso ao Mercado Livre.')
        with ThreadPoolExecutor(max_workers=min(6, len(lista))) as ex:
            info = list(ex.map(lambda e: etiquetas.info_envio_ml(e, tokens, str(provavel.get(e) or '')), lista))
        _guarda_situacao(info)
        return jsonify(ok=True, somente_leitura=True, info=info, avisos=avisos)
    except Exception as exc:
        return _erro_etiquetas(exc)


# Situação de cada envio do ML lida há pouco (a tela acabou de consultar): evita ler tudo de novo ao gerar o PDF.
# Só guarda resposta certa ('ok' ou 'cancelada'); o que não deu para saber é lido de novo.
SITUACAO_VALE_S, MAX_CONFERIR_AO_GERAR = 600, 80
_SITUACAO, _TRAVA_SITUACAO = {}, threading.Lock()


def _guarda_situacao(infos):
    agora = time.monotonic()
    with _TRAVA_SITUACAO:
        for k in [k for k, v in _SITUACAO.items() if agora - v[1] > SITUACAO_VALE_S]:
            del _SITUACAO[k]
        for i in infos:
            if i.get('situacao'):
                _SITUACAO[i['envio']] = (i['situacao'], agora)


def _ler_situacao_ml(envios_, contas):
    """{envio: 'ok' | 'cancelada'} lido AGORA no ML; envio que não deu para conferir fica de fora."""
    tokens = {}
    for conta in fontes.CONTAS:
        try:
            tokens[conta] = fontes.token(conta)
        except Exception:
            log.warning('Sem acesso à conta %s para conferir cancelamento', conta)
    if not tokens:
        return {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        info = list(ex.map(lambda e: etiquetas.info_envio_ml(e, tokens, contas.get(e) or ''), envios_))
    _guarda_situacao(info)
    return {i['envio']: i['situacao'] for i in info if i.get('situacao')}


def _ler_situacao_shopee(pedidos):
    try:
        return shopee.situacoes(pedidos)
    except Exception:
        log.warning('Não consegui conferir cancelamento na Shopee')
        return {}


def _situacoes(etqs):
    """{página: 'ok' | 'cancelada' | 'nao_conferida' | 'sem_consulta'}. nao_conferida = é do ML ou da Shopee e a resposta não veio
    (só sai com autorização); sem_consulta = não há onde consultar (TikTok, etiqueta sem número)."""
    ml = {e['envio']: e.get('conta') or '' for e in etqs if e.get('envio') and e.get('plataforma') in ('ML', '') and etiquetas._RE_NUM.match(str(e['envio']))}
    agora = time.monotonic()
    with _TRAVA_SITUACAO:
        lidas = {k: _SITUACAO[k][0] for k in ml if k in _SITUACAO and agora - _SITUACAO[k][1] <= SITUACAO_VALE_S}
    faltam = [k for k in ml if k not in lidas][:MAX_CONFERIR_AO_GERAR]
    if faltam:
        lidas.update(_ler_situacao_ml(faltam, ml))
    sns = list(dict.fromkeys(e['pedido'] for e in etqs if e.get('plataforma') == 'SHOPEE' and shopee.numero_valido(e.get('pedido'))))
    da_shopee = _ler_situacao_shopee(sns) if sns else {}
    saida = {}
    for e in etqs:
        if e.get('plataforma') == 'SHOPEE':
            sit = da_shopee.get(e.get('pedido')) or ('nao_conferida' if e.get('pedido') in sns else 'sem_consulta')
        else:
            sit = lidas.get(e.get('envio')) or ('nao_conferida' if e.get('plataforma') == 'ML' and e.get('envio') in ml else 'sem_consulta')
        saida[e['pagina']] = sit
    return saida


def _resumo_etiqueta(e):
    return {'pagina': e['pagina'], 'seq': e.get('seq'), 'pedido': e.get('pedido') or '', 'envio': e.get('envio') or '', 'conta': e.get('conta') or '',
            'skus': ', '.join(x['sku'] for x in e.get('itens') or [])}


MIN_AUTORIZA_NOME, MIN_AUTORIZA_MOTIVO = 2, 3
_TRAVA_ELISSON, _TRAVA_ETIQUETAS = threading.Lock(), threading.Lock()
_RE_IMPRESSO = re.compile(r'^\d{2}/\d{2}/\d{4} \d{2}:\d{2}$')


def _extras_etiquetas():
    try:
        extras = json.loads(request.form.get('extras') or '{}')
    except ValueError:
        extras = {}
    return extras if isinstance(extras, dict) else {}


def _paginas_texto(lista):
    ps = sorted(x + 1 for x in lista)
    return ', '.join(map(str, ps[:15])) + (' e mais %d' % (len(ps) - 15) if len(ps) > 15 else '')


def _ler_etiquetas(dados):
    """Lê o PDF e aplica a barreira da aba (rota do Elisson ou campo `prefixo=elisson` = aba Etiquetas Elisson) -> (etiquetas, páginas repetidas).
    Na aba do Elisson só entra etiqueta que é dele com certeza; na nossa, etiqueta dele é recusada. Um PDF com alguma
    etiqueta da outra aba é recusado inteiro: é sinal de arquivo trocado."""
    etqs, hora = etiquetas.ler(dados), (request.form.get('hora') or '').strip()
    if request.form.get('prefixo') != 'elisson' and not request.path.startswith('/api/etiquetas-elisson/'):
        dele = [e['pagina'] for e in etqs if elisson.e_dele(e)]
        if dele:
            raise etiquetas.PdfInvalido('Este PDF tem %d etiqueta(s) do Elisson (página %s). Nada foi gerado. Use a aba Etiquetas Elisson: '
                                        'é lá que elas ficam anotadas para a cobrança.' % (len(dele), _paginas_texto(dele)))
        return etiquetas.aplicar_extras(etqs, _extras_etiquetas(), hora), []
    try:
        manuais = json.loads(request.form.get('manuais') or '{}')
    except ValueError:
        manuais = {}
    total = len(etqs)
    etqs, fora, copias = elisson.preparar(etqs, manuais if isinstance(manuais, dict) else {})
    if fora:
        raise etiquetas.PdfInvalido('Arquivo recusado: %d de %d etiqueta(s) não são do Elisson (página %s). Motivo: %s. Nada foi gerado. '
                                    'Se são das nossas lojas, use a aba Etiquetas UpSeller; se são dele, baixe o PDF de novo na conta dele do UpSeller.'
                                    % (len(fora), total, _paginas_texto(x['pagina'] for x in fora), fora[0]['motivo']))
    # nada da tela (conta, pedido, SKU) entra aqui: as nossas contas do ML e da Shopee não enxergam as vendas dele
    return etiquetas.aplicar_extras(etqs, {}, hora), copias


def _form_etiquetas():
    """Lê o PDF, os extras da tela (conta/pedido/coleta do ML, produtos da Shopee) e a data/hora da impressão (a da tela, para os dois
    arquivos saírem com a mesma; sem ela, a do servidor no horário de Brasília)."""
    dados = _pdf_etiquetas()
    impresso = (request.form.get('impresso') or '').strip()
    if not _RE_IMPRESSO.match(impresso):
        impresso = datetime.now(FUSO).strftime('%d/%m/%Y %H:%M')
    etqs, _ = _ler_etiquetas(dados)
    try:
        pular = {int(x) for x in json.loads(request.form.get('pular') or '[]')}
    except (ValueError, TypeError):
        pular = set()
    if pular:      # "Gerar só as novas": tira as que já foram geradas e renumera a sequência (Nº x/N)
        etqs = etiquetas.ordenar([e for e in etqs if e['pagina'] not in pular])
        if not etqs:
            raise envios.ArquivoInvalido('Todas as etiquetas deste PDF já foram geradas antes. Para gerar de novo, peça a autorização.')
    sem = [e for e in etqs if e.get('falta_sku')]
    if sem:
        raise envios.ArquivoInvalido('%d etiqueta(s) do Elisson sem SKU certo (página %s: %s). Elas não saem sem o SKU: preencha o SKU na tela.'
                                     % (len(sem), _paginas_texto(e['pagina'] for e in sem), sem[0]['falta_sku']))
    return dados, etqs, impresso


def _nome_arquivo(prefixo, impresso):
    """grande_03-12-2026_22-55.pdf / pequena_03-12-2026_22-55.pdf"""
    data, hora = impresso.split(' ')
    return '%s_%s_%s.pdf' % (prefixo, data.replace('/', '-'), hora.replace(':', '-'))


@app.post('/api/etiquetas/pequena')
def api_etiquetas_pequena():
    """Etiquetas 60x40 de conferência de devolução: 2 por venda (dentro e fora da embalagem), mesma ordem e numeração."""
    try:
        _, etqs, impresso = _form_etiquetas()
        if request.form.get('prefixo') != 'elisson':
            sit = _situacoes(etqs)
            fora = [e['pagina'] for e in etqs if sit[e['pagina']] == 'cancelada']
            if fora:
                raise envios.ArquivoInvalido('Venda cancelada na página %s do PDF. Nada foi gerado: anexe o PDF de novo.' % _paginas_texto(fora))
        pdf = etiquetas.gerar_pequena(etqs, impresso)
        log.info('ETIQUETAS pequenas 60x40 geradas: %d vendas', len(etqs))
        return send_file(BytesIO(pdf), mimetype='application/pdf', as_attachment=True, download_name=_nome_arquivo(('elisson_' if request.form.get('prefixo') == 'elisson' else '') + ('pequena_reimpressao' if request.form.get('reimpressao') == '1' else 'pequena'), impresso))
    except Exception as exc:
        return _erro_etiquetas(exc)


@app.post('/api/etiquetas/gerar')
def api_etiquetas_gerar():
    """Devolve o PDF novo (10x15): metade etiqueta original, metade SKU grande; em ordem de SKU.

    Antes, consulta na planilha (aba 'Etiquetas geradas') se alguma etiqueta já foi gerada. Se foi, só gera com
    `autorizado_por` + `motivo` (senão responde 409 com a lista das repetidas). Venda CANCELADA nunca sai (409 com `canceladas`,
    mesmo com autorização) e a que não deu para conferir segue a regra da repetida: só com autorização. Depois de montar o PDF anota cada
    etiqueta na planilha; se a planilha falhar, o PDF não é entregue (nada sai sem registro). Nada muda no ML/UpSeller."""
    return _gerar_etiquetas(False)


@app.post('/api/etiquetas-elisson/gerar')
def api_etiquetas_elisson_gerar():
    """Igual à aba UpSeller, mas com histórico PRÓPRIO (aba 'Etiquetas Elisson' da planilha) e a reimpressão exige também
    `reimpresso_por` (quem está reimprimindo), além de `autorizado_por` e `motivo`. Data e hora ficam anotadas em cada linha."""
    return _gerar_etiquetas(True)


def _gerar_etiquetas(aba_elisson):
    with (_TRAVA_ELISSON if aba_elisson else _TRAVA_ETIQUETAS):       # duas pessoas com o mesmo PDF: a segunda já encontra o registro da primeira
        return _gerar_etiquetas_aba(aba_elisson)


def _gerar_etiquetas_aba(aba_elisson):
    try:
        dados, etqs, impresso = _form_etiquetas()
        quem = ' '.join((request.form.get('autorizado_por') or '').split())[:80]
        motivo = ' '.join((request.form.get('motivo') or '').split())[:300]
        resp_reimp = ' '.join((request.form.get('reimpresso_por') or '').split())[:80] if aba_elisson else ''
        consulta = fontes.etiquetas_elisson_consultar if aba_elisson else fontes.etiquetas_geradas_consultar
        registra = fontes.etiquetas_elisson_registrar if aba_elisson else fontes.etiquetas_geradas_registrar
        sit = {} if aba_elisson else _situacoes(etqs)             # as vendas do Elisson são de contas que o painel não enxerga
        canceladas = [_resumo_etiqueta(e) for e in etqs if sit.get(e['pagina']) == 'cancelada']
        chaves = [{'pedido': e.get('pedido') or '', 'envio': e.get('envio') or '', 'upseller': e.get('upseller') or ''} for e in etqs]
        consultar = [i for i, k in enumerate(chaves) if any(k.values())]
        achados = consulta([chaves[i] for i in consultar]) if consultar else {}
        repetidas = {consultar[i]: v for i, v in achados.items() if sit.get(etqs[consultar[i]]['pagina']) != 'cancelada'}
        duvida = {i for i, e in enumerate(etqs) if sit.get(e['pagina']) == 'nao_conferida'}
        faltam = (len(quem) < MIN_AUTORIZA_NOME or len(motivo) < MIN_AUTORIZA_MOTIVO or (aba_elisson and len(resp_reimp) < MIN_AUTORIZA_NOME))
        if canceladas or ((repetidas or duvida) and faltam):
            lista = [dict(repetidas.get(i) or {}, **_resumo_etiqueta(etqs[i]), nao_conferida=i in duvida)
                     for i in sorted(set(repetidas) | duvida)] if faltam else []
            erro = ('%d de %d etiqueta(s) já foram geradas antes%s. Para gerar, escreva %squem autoriza e o motivo, '
                    'ou gere só as novas.' % (len(lista), len(etqs), ' ou não puderam ser conferidas (cancelamento)' if duvida else '', 'quem está reimprimindo, ' if aba_elisson else ''))
            if canceladas:
                erro = 'Venda cancelada na página %s do PDF: a etiqueta não sai. Anexe o PDF de novo.' % _paginas_texto(x['pagina'] for x in canceladas)
            elif quem or motivo or resp_reimp:
                erro = ('Para gerar de novo, escreva o seu nome (quem reimprime), o nome de quem autoriza e o motivo (2 letras ou mais nos nomes, 3 no motivo).'
                        if aba_elisson else 'Para gerar de novo, escreva o nome de quem autoriza (2 letras ou mais) e o motivo (3 letras ou mais).')
            return jsonify(ok=False, error=erro, repetidas=lista, canceladas=canceladas, total=len(etqs)), 409
        pdf = etiquetas.gerar(dados, etqs, em_pe=request.form.get('deitada') != '1', impresso=impresso)
        nome = _nome_arquivo(('elisson_' if aba_elisson else '') + ('grande_reimpressao' if repetidas else 'grande'), impresso)
        regs = []
        for i, e in enumerate(etqs):
            if not any(chaves[i].values()):
                continue
            reimp, autorizada = i in repetidas, i in repetidas or i in duvida
            reg = dict(chaves[i], tipo='REIMPRESSAO' if reimp else 'GERADA', conta=e.get('conta') or '', plataforma=e.get('plataforma') or '',
                       skus=elisson.texto_skus(e), arquivo=nome,
                       autorizado_por=quem if autorizada else '', motivo=motivo if autorizada else '')
            if aba_elisson:
                reg['reimpresso_por'] = resp_reimp if reimp else ''
                reg['qtd'] = elisson.quantidade(e)
            regs.append(reg)
        if regs:
            registra(regs)
        log.info('ETIQUETAS%s geradas: %d (reimpressas com autorização: %d%s)', ' ELISSON' if aba_elisson else '', len(etqs), len(repetidas),
                 ', por %s, autorizado por %s' % (resp_reimp or '-', quem) if repetidas else '')
        resp = send_file(BytesIO(pdf), mimetype='application/pdf', as_attachment=True, download_name=nome)
        resp.headers['X-Etiquetas-Reimpressas'] = str(len(repetidas))
        resp.headers['X-Etiquetas-Sem-Registro'] = str(len(etqs) - len(regs))
        resp.headers['X-Etiquetas-Sem-Consulta'] = str(sum(1 for v in sit.values() if v == 'sem_consulta'))
        resp.headers['X-Etiquetas-Manta'] = str(etiquetas.resumo(etqs)['mantas'])
        return resp
    except Exception as exc:
        return _erro_etiquetas(exc)


@app.post('/api/envios/ler')
def api_ler():
    """Lê o relatório e diz de quais produtos vale buscar frete e custo (só os que precisam de envio)."""
    try:
        arq, nome = _arquivo('relatorio')
        params = _params_form()
        itens = envios.ler_relatorio(arq)
        pend = envios.pendencias(itens, params)
        return jsonify(ok=True, arquivo=nome, produtos=len(itens), pendencias=pend,
                       skus=sorted({p['sku'] for p in pend if p['sku']}))
    except Exception as exc:
        return _erro(exc)


@app.post('/api/envios/custos')
def api_custos():
    try:
        corpo = request.get_json(silent=True) or {}
        skus = corpo.get('skus')
        if not isinstance(skus, list) or not 1 <= len(skus) <= 200 or not all(isinstance(x, str) and 0 < len(x) <= 80 for x in skus):
            raise envios.ArquivoInvalido('Lista de SKUs inválida.')
        return jsonify(ok=True, custos=fontes.custos(skus))
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/envios/aptos')
def api_aptos():
    try:
        return jsonify(ok=True, skus=fontes.aptos_full())
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/envios/fretes')
def api_fretes():
    try:
        corpo = request.get_json(silent=True) or {}
        conta = corpo.get('conta')
        itens = corpo.get('itens')
        if conta not in fontes.CONTAS:
            raise envios.ArquivoInvalido('Escolha a conta do Mercado Livre.')
        if not isinstance(itens, list) or not 1 <= len(itens) <= 10:
            raise envios.ArquivoInvalido('Envie de 1 a 10 produtos por vez.')
        limpos = []
        for i in itens:
            cod = str((i or {}).get('codigo_ml') or '').strip() if isinstance(i, dict) else ''
            mlbs = [str(m).strip() for m in (i.get('mlbs') or [])[:5]] if isinstance(i, dict) else []
            if not cod or len(cod) > 40 or not all(m.startswith('MLB') and m[3:].isdigit() for m in mlbs):
                raise envios.ArquivoInvalido('Produto inválido na lista.')
            limpos.append({'codigo_ml': cod, 'mlbs': mlbs})
        resultados, pendentes = fontes.fretes(conta, limpos)
        return jsonify(ok=True, fretes=resultados, pendentes=pendentes)
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/envios/calcular')
def api_calcular():
    try:
        arq, nome = _arquivo('relatorio')
        params = _params_form()
        try:
            base = json.loads(request.form.get('base') or '{}')
        except ValueError:
            raise envios.ArquivoInvalido('Frete e custo inválidos. Calcule de novo.')
        if not isinstance(base, dict):
            raise envios.ArquivoInvalido('Frete e custo inválidos. Calcule de novo.')
        itens = envios.ler_relatorio(arq)
        linhas = envios.calcular(itens, base, params)
        return jsonify(ok=True, arquivo=nome, linhas=linhas, contagens=envios.contagens(linhas),
                       parametros={k: str(v) for k, v in params.items()})
    except Exception as exc:
        return _erro(exc)


def _seguro(v):
    """Evita que texto vindo de planilhas seja lido como fórmula no Excel (começa com = + - @)."""
    t = '' if v is None else str(v)
    return "'" + t if t[:1] in ('=', '+', '@') else t


def _sem_traco(v):
    t = str(v or '').strip()
    return '' if t == '-' else t


def _linhas_validas(bruto):
    if not isinstance(bruto, list) or not bruto or len(bruto) > envios.MAX_LINHAS:
        raise envios.ArquivoInvalido('Nada para exportar.')
    saida = []
    for r in bruto:
        if not isinstance(r, dict):
            raise envios.ArquivoInvalido('Dados inválidos.')
        try:
            qtd = int(r.get('qtd') or 0)
            calc = int(r.get('qtd_calc') or 0)
        except (TypeError, ValueError):
            raise envios.ArquivoInvalido('Quantidade inválida.')
        if not 0 <= qtd <= 100000:
            raise envios.ArquivoInvalido('Quantidade fora do limite (0 a 100000).')
        mlbs = r.get('mlbs') if isinstance(r.get('mlbs'), list) else []
        saida.append(dict(
            incluir=r.get('incluir') is True and qtd > 0, qtd=qtd, qtd_calc=calc, apto=r.get('apto') if isinstance(r.get('apto'), bool) else None,
            status=r.get('status') if r.get('status') in envios.ROTULOS else envios.ST_SEM_DADOS,
            tipo=str(r.get('tipo') or '')[:20], codigo_ml=str(r.get('codigo_ml') or '')[:40], mlbu=str(r.get('mlbu') or '')[:40],
            sku=str(r.get('sku') or '')[:80], produto=str(r.get('produto') or '')[:200],
            mlbs=[str(m)[:30] for m in mlbs[:50]], motivo=str(r.get('motivo') or '')[:300],
            vendas=int(r.get('vendas') or 0), estoque_total=int(r.get('estoque_total') or 0),
            frete=r.get('frete'), custo=r.get('custo'), impacto_pct=r.get('impacto_pct'),
            urgencia=_sem_traco(r.get('urgencia'))[:30], prazo=_sem_traco(r.get('prazo'))[:20]))
    return saida


def _num(v):
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _mlb_envio(r):
    """MLB que vai na coluna A (para copiar e colar no painel do ML): o primeiro anúncio do produto."""
    return str(r['mlbs'][0]) if r['mlbs'] else r['codigo_ml']


def _destacar_ab(ws, h):
    """Colunas A e B (MLB/SKU e quantidade) com cor própria; B em negrito. h = linha do cabeçalho."""
    from openpyxl.styles import Font, PatternFill
    for i in (1, 2):
        c = ws.cell(h, i)
        c.fill, c.font = PatternFill('solid', fgColor='B45F06'), Font(name='Arial', bold=True, color='FFFFFF')
    cor = PatternFill('solid', fgColor='FFF2CC')
    for n in range(h + 1, ws.max_row + 1):
        a, b = ws.cell(n, 1), ws.cell(n, 2)
        a.fill = b.fill = cor
        a.font, b.font = Font(name='Arial', size=10, bold=a.value == 'TOTAL'), Font(name='Arial', size=11, bold=True)
        a.number_format = '@'


def _apto_txt(r):
    return 'Sim' if r['apto'] is True else 'Não' if r['apto'] is False else '—'


def _resumo_formulas(ws_resumo, h_resumo, aba_origem, h_origem, col_sku='E', col_qtd='B', ate=5000):
    """Troca as quantidades do 'Resumo por SKU' por fórmulas que somam a aba de origem (SKU igual, maiúsculas contam).
    Assim, apagar ou mudar linhas na aba de origem atualiza o resumo sozinho. h_* = linha do cabeçalho."""
    ref = "'%s'!$%s$%d:$%s$%d"
    skus = ref % (aba_origem, col_sku, h_origem + 1, col_sku, ate)
    qtds = ref % (aba_origem, col_qtd, h_origem + 1, col_qtd, ate)
    ult = ws_resumo.max_row                     # linha do TOTAL
    for n in range(h_resumo + 1, ult):
        ws_resumo.cell(n, 2).value = '=SUMPRODUCT(EXACT(%s,A%d)*%s)' % (skus, n, qtds)
    if ult > h_resumo + 1:
        ws_resumo.cell(ult, 2).value = '=SUM(B%d:B%d)' % (h_resumo + 1, ult - 1)


def _total_formula(ws, h, col='B'):
    """TOTAL da aba (última linha) vira soma das linhas de cima: apagar uma linha atualiza o total."""
    ult = ws.max_row
    if ult > h + 1:
        ws['%s%d' % (col, ult)] = '=SUM(%s%d:%s%d)' % (col, h + 1, col, ult - 1)


def _gerar_xlsx_grupo(linhas, grupo, coleta=None):
    """Relatório separado: só os produtos do grupo (aptos ou não aptos para Full) que estão marcados para enviar,
    mais a aba 'Resumo por SKU' desses produtos."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    quer = grupo == 'aptos'
    sel = sorted([r for r in linhas if r['apto'] is quer and r['incluir'] and r['qtd'] > 0], key=lambda x: (x['sku'], x['codigo_ml']))
    marcados = sel
    agora = datetime.now(FUSO)
    coleta = coleta or {}
    wb = Workbook(); ws = wb.active; ws.title = ('Aptos para Full' if quer else 'Não aptos para Full')
    ws.append(['MLB', 'Quantidade para envio', 'Situação', 'Código ML', 'SKU', 'Produto', 'MLBs (anúncios)', 'Vendas 30 dias', 'Estoque no Full', 'Frete (R$)', 'Custo (R$)',
               'Frete / custo (%)', 'Qtd calculada', 'Tipo', 'Motivo'])
    for c in ws[1]:
        c.font, c.fill, c.alignment = Font(name='Arial', bold=True, color='FFFFFF'), PatternFill('solid', fgColor='1F3A5F'), Alignment(vertical='center', wrap_text=True)
    for r in sel:
        ws.append([_seguro(_mlb_envio(r)), r['qtd'], envios.ROTULOS[r['status']], _seguro(r['codigo_ml']), _seguro(r['sku']), _seguro(r['produto']),
                   _seguro(', '.join(r['mlbs'])), r['vendas'], r['estoque_total'], _num(r['frete']), _num(r['custo']), _num(r['impacto_pct']), r['qtd_calc'], r['tipo'], _seguro(r['motivo'])])
    ws.append(['TOTAL', sum(r['qtd'] for r in marcados)])
    for c in ws[ws.max_row]:
        c.font = Font(name='Arial', bold=True)
    for linha in ws.iter_rows(min_row=2, max_row=ws.max_row - 1):
        for c in linha:
            c.font = Font(name='Arial', size=10)
        for i in (9, 10):
            linha[i].number_format = '#,##0.00'
        linha[11].number_format = '0.0'
    for i, w in enumerate([18, 14, 18, 14, 22, 52, 34, 12, 12, 12, 12, 14, 12, 12, 60], 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = 'A2'; ws.auto_filter.ref = 'A1:%s%d' % (get_column_letter(15), ws.max_row - 1)
    _destacar_ab(ws, 1)
    # aba de resumo por SKU (só o que está marcado neste grupo)
    resumo = envios.resumo_sku(marcados)
    w2 = wb.create_sheet('Resumo por SKU')
    w2.append(['Data da coleta', coleta.get('data') or agora.strftime('%d/%m/%Y')]); w2.append(['Número da coleta', _seguro(coleta.get('numero') or '')]); w2.append([])
    for linha in w2.iter_rows(min_row=1, max_row=2):
        linha[0].font, linha[1].font = Font(name='Arial', bold=True), Font(name='Arial', size=11)
    w2.append(['SKU', 'Quantidade total'])
    for c in w2[4]:
        c.font, c.fill, c.alignment = Font(name='Arial', bold=True, color='FFFFFF'), PatternFill('solid', fgColor='1F3A5F'), Alignment(vertical='center')
    for t in resumo:
        w2.append([_seguro(t['sku']), t['qtd']])
    w2.append(['TOTAL', sum(t['qtd'] for t in resumo)])
    w2.column_dimensions['A'].width = 30; w2.column_dimensions['B'].width = 18
    w2.freeze_panes = 'A5'; w2.auto_filter.ref = 'A4:B%d' % w2.max_row
    _destacar_ab(w2, 4)
    _total_formula(ws, 1)
    _resumo_formulas(w2, 4, ws.title, 1)
    buf = BytesIO(); wb.save(buf); buf.seek(0)
    return buf, '%s_%s.xlsx' % ('aptos_full' if quer else 'nao_aptos_full', agora.strftime('%Y-%m-%d_%H%M')), len(sel)


def _gerar_xlsx(linhas, params, tipo, arquivo_ml='', coleta=None, so_aptos=False):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    enviar = [r for r in linhas if r['incluir']]
    resumo = envios.resumo_sku(enviar)
    agora = datetime.now(FUSO)
    wb = Workbook()
    cab_fonte = Font(name='Arial', bold=True, color='FFFFFF')
    cab_fill = PatternFill('solid', fgColor='1F3A5F')
    fonte = Font(name='Arial', size=10)

    def aba(ws, cabecalho, linhas_dados, larguras, total=None, fmt=None, topo=None, destacar=True):
        for t in (topo or []):
            ws.append(t)
        if topo:
            for linha in ws.iter_rows():
                linha[0].font = Font(name='Arial', bold=True)
                linha[1].font = Font(name='Arial', size=11)
            ws.append([])
        h = len(topo) + 2 if topo else 1        # linha do cabeçalho (depois do topo e de uma linha em branco)
        ws.append(cabecalho)
        for c in ws[h]:
            c.font, c.fill, c.alignment = cab_fonte, cab_fill, Alignment(vertical='center', wrap_text=True)
        for linha in linhas_dados:
            ws.append(linha)
        if total:
            ws.append(total)
            for c in ws[ws.max_row]:
                c.font = Font(name='Arial', bold=True)
        for linha in ws.iter_rows(min_row=h + 1):
            for c in linha:
                if c.font is None or not c.font.bold:
                    c.font = fonte
        for i, w in enumerate(larguras, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        for col, f in (fmt or {}).items():
            for c in ws[col][h:]:
                c.number_format = f
        ws.freeze_panes = 'A%d' % (h + 1)
        ws.auto_filter.ref = '%s%d:%s%d' % ('A', h, get_column_letter(len(cabecalho)), ws.max_row)
        if destacar:
            _destacar_ab(ws, h)

    def origem(r):
        if r['status'] != envios.ST_ENVIAR:
            return 'Incluído manualmente (%s)' % envios.ROTULOS[r['status']].lower()
        if r['qtd'] != r['qtd_calc']:
            return 'Quantidade editada (calculado: %d)' % r['qtd_calc']
        return 'Regra'

    ws = wb.active
    if tipo == 'envio':
        ws.title = 'Enviar'
        aba(ws, ['MLB', 'Quantidade para envio', 'Código ML', 'Número do produto', 'SKU', 'Produto', 'MLBs (anúncios)', 'Tipo', 'Origem', 'Apto para Full', 'Urgência ML', 'Prazo limite'],
            [[_seguro(_mlb_envio(r)), r['qtd'], _seguro(r['codigo_ml']), _seguro(r['mlbu']), _seguro(r['sku']), _seguro(r['produto']), _seguro(', '.join(r['mlbs'])),
              r['tipo'] or 'Reposição', origem(r), _apto_txt(r), _seguro(r['urgencia']), _seguro(r['prazo'])] for r in sorted(enviar, key=lambda x: (x['sku'], x['codigo_ml']))],
            [18, 14, 14, 18, 22, 52, 34, 12, 30, 14, 14, 12], total=['TOTAL', sum(r['qtd'] for r in enviar)])
    ws2 = wb.active if tipo == 'producao' else wb.create_sheet()
    ws2.title = 'Resumo por SKU'
    coleta = coleta or {}
    aba(ws2, ['SKU', 'Quantidade total'], [[_seguro(t['sku']), t['qtd']] for t in resumo],
        [30, 18], total=['TOTAL', sum(t['qtd'] for t in resumo)],
        topo=[['Data da coleta', coleta.get('data') or agora.strftime('%d/%m/%Y')], ['Número da coleta', _seguro(coleta.get('numero') or '')]])
    if tipo == 'envio':
        _total_formula(ws, 1)
        _resumo_formulas(ws2, 4, 'Enviar', 1)
        fora = [r for r in linhas if not r['incluir']]
        ws3 = wb.create_sheet('Fora do envio')
        aba(ws3, ['MLB', 'Qtd calculada', 'Situação', 'Código ML', 'SKU', 'Produto', 'Vendas 30 dias', 'Estoque no Full', 'Frete (R$)', 'Custo (R$)', 'Frete / custo (%)', 'Motivo'],
            [[_seguro(_mlb_envio(r)), r['qtd_calc'], envios.ROTULOS[r['status']], _seguro(r['codigo_ml']), _seguro(r['sku']), _seguro(r['produto']), r['vendas'], r['estoque_total'],
              _num(r['frete']), _num(r['custo']), _num(r['impacto_pct']), _seguro(r['motivo'])]
             for r in sorted(fora, key=lambda x: (x['status'], x['sku']))],
            [18, 14, 18, 14, 22, 52, 14, 14, 12, 12, 16, 60], fmt={'I': '#,##0.00', 'J': '#,##0.00', 'K': '0.0'})
        wsp = wb.create_sheet('Parâmetros')
        for linha in (['Gerado em', agora.strftime('%d/%m/%Y %H:%M')], ['Relatório do ML', _seguro(arquivo_ml)],
                      ['Meses de estoque no Full', params.get('meses')], ['Limite de frete sobre o custo (%)', params.get('limite_frete_pct')],
                      ['Data da coleta', coleta.get('data') or agora.strftime('%d/%m/%Y')], ['Número da coleta', _seguro(coleta.get('numero') or '')],
                      ['Unidades do envio-teste', params.get('qtd_teste')], ['Produtos a enviar', len(enviar)],
                      ['Unidades a enviar', sum(r['qtd'] for r in enviar)], ['SKUs diferentes', len(resumo)],
                      ['Aptos para Full a enviar', sum(1 for r in enviar if r['apto'] is True)], ['Não aptos incluídos manualmente', sum(1 for r in enviar if r['apto'] is False)]):
            wsp.append(linha)
        wsp.column_dimensions['A'].width = 34
        wsp.column_dimensions['B'].width = 40
        for linha in wsp.iter_rows():
            linha[0].font = Font(name='Arial', bold=True)
            linha[1].font = fonte
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    sufixo = ''.join(ch for ch in str(coleta.get('numero') or '') if ch.isalnum() or ch in '-_')[:20]
    nome = '%s%s_%s.xlsx' % (('envio_full_aptos' if so_aptos else 'envio_full') if tipo == 'envio' else 'resumo_por_sku', ('_coleta' + sufixo) if sufixo else '', agora.strftime('%Y-%m-%d_%H%M'))
    return buf, nome


def _data(v):
    try:
        d = datetime.strptime(str(v), '%Y-%m-%d')
    except ValueError:
        raise envios.ArquivoInvalido('Data inválida.')
    return d


@app.post('/api/candidatos/pedidos')
def api_cand_pedidos():
    try:
        c = request.get_json(silent=True) or {}
        if c.get('conta') not in fontes.CONTAS:
            raise envios.ArquivoInvalido('Escolha a conta do Mercado Livre.')
        de, ate = _data(c.get('de')), _data(c.get('ate'))
        if ate < de or (ate - de).days > 31:
            raise envios.ArquivoInvalido('Período inválido (máximo de 31 dias por consulta).')
        off = c.get('offset', 0)
        if not isinstance(off, int) or isinstance(off, bool) or not 0 <= off <= 20000:
            raise envios.ArquivoInvalido('Posição inválida.')
        r = fontes.pedidos_pagina(c['conta'], de.strftime('%Y-%m-%d'), ate.strftime('%Y-%m-%d'), off)
        return jsonify(ok=True, **r)
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/candidatos/itens')
def api_cand_itens():
    try:
        c = request.get_json(silent=True) or {}
        ids = c.get('ids')
        if c.get('conta') not in fontes.CONTAS:
            raise envios.ArquivoInvalido('Escolha a conta do Mercado Livre.')
        if not isinstance(ids, list) or not 1 <= len(ids) <= 20 or not all(isinstance(i, str) and fontes._MLB.match(i) for i in ids):
            raise envios.ArquivoInvalido('Lista de anúncios inválida.')
        return jsonify(ok=True, itens=fontes.itens_info(c['conta'], ids))
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/candidatos/exportar')
def api_cand_exportar():
    try:
        c = request.get_json(silent=True) or {}
        bruto = c.get('linhas')
        if not isinstance(bruto, list) or not 1 <= len(bruto) <= 20000:
            raise envios.ArquivoInvalido('Nada para exportar.')
        linhas = []
        for r in bruto:
            if not isinstance(r, dict):
                raise envios.ArquivoInvalido('Dados inválidos.')
            linhas.append({k: (_seguro(str(r.get(k) or ''))[:200] if k in ('conta', 'sku', 'produto', 'mlbs', 'envio', 'situacao') else _num(r.get(k)))
                           for k in ('conta', 'sku', 'produto', 'mlbs', 'envio', 'situacao', 'unidades', 'pedidos', 'valor', 'preco_medio', 'por_dia', 'custo', 'custo_total', 'estoque')})
        buf, nome = _gerar_xlsx_candidatos(linhas, str(c.get('periodo') or '')[:60])
        return send_file(buf, mimetype=XLSX, as_attachment=True, download_name=nome)
    except Exception as exc:
        return _erro(exc)


def _gerar_xlsx_candidatos(linhas, periodo):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook(); ws = wb.active; ws.title = 'Candidatos ao Full'
    cab = ['Conta', 'SKU', 'Produto', 'MLBs', 'Envio atual', 'Situação', 'Unidades', 'Pedidos', 'Faturamento (R$)', 'Preço médio (R$)', 'Vendas/dia', 'Custo unit. (R$)', 'Custo total (R$)', 'Estoque do anúncio']
    ws.append(cab)
    for r in linhas:
        ws.append([r['conta'], r['sku'], r['produto'], r['mlbs'], r['envio'], r['situacao'], r['unidades'], r['pedidos'], r['valor'], r['preco_medio'], r['por_dia'], r['custo'], r['custo_total'], r['estoque']])
    for c in ws[1]:
        c.font = Font(name='Arial', bold=True, color='FFFFFF'); c.fill = PatternFill('solid', fgColor='1F3A5F'); c.alignment = Alignment(wrap_text=True, vertical='center')
    for linha in ws.iter_rows(min_row=2):
        for c in linha:
            c.font = Font(name='Arial', size=10)
        for i in (8, 9, 10, 12, 13):
            linha[i].number_format = '#,##0.00'
    for i, w in enumerate([8, 22, 50, 28, 18, 12, 10, 10, 16, 16, 11, 14, 15, 12], 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = 'A2'; ws.auto_filter.ref = ws.dimensions
    ws2 = wb.create_sheet('Parâmetros')
    ws2.append(['Gerado em', datetime.now(FUSO).strftime('%d/%m/%Y %H:%M')]); ws2.append(['Período', periodo])
    ws2.append(['Observação', 'Vendas de anúncios que não são Full hoje. Envio atual = tipo de envio do anúncio agora; custo da planilha de custos.'])
    ws2.column_dimensions['A'].width = 14; ws2.column_dimensions['B'].width = 90
    buf = BytesIO(); wb.save(buf); buf.seek(0)
    return buf, 'candidatos_full_%s.xlsx' % datetime.now(FUSO).strftime('%Y-%m-%d_%H%M')


@app.post('/api/envios/exportar')
def api_exportar():
    try:
        corpo = request.get_json(silent=True) or {}
        tipo = corpo.get('tipo')
        if tipo not in ('envio', 'envio_aptos', 'producao', 'aptos', 'nao_aptos'):
            raise envios.ArquivoInvalido('Tipo de planilha inválido.')
        linhas = _linhas_validas(corpo.get('linhas'))
        so_aptos = tipo == 'envio_aptos'
        if so_aptos:                                # mesma planilha de envio, só com os aptos para Full
            tipo = 'envio'
            linhas = [r for r in linhas if r['apto'] is True]
            if not any(r['incluir'] for r in linhas):
                raise envios.ArquivoInvalido('Nenhum produto apto para Full está marcado para enviar.')
        if tipo in ('envio', 'producao') and not any(r['incluir'] for r in linhas):
            raise envios.ArquivoInvalido('Nenhum produto marcado para enviar.')
        params = corpo.get('parametros') if isinstance(corpo.get('parametros'), dict) else {}
        col = corpo.get('coleta') if isinstance(corpo.get('coleta'), dict) else {}
        try:
            data = datetime.strptime(str(col.get('data') or ''), '%Y-%m-%d').strftime('%d/%m/%Y')
        except ValueError:
            data = ''
        coleta = {'data': data, 'numero': str(col.get('numero') or '').strip()[:30]}
        if tipo in ('aptos', 'nao_aptos'):
            buf, nome, n = _gerar_xlsx_grupo(linhas, tipo, coleta)
            if not n:
                raise envios.ArquivoInvalido('Nenhum produto %s está marcado para enviar.' % ('apto' if tipo == 'aptos' else 'não apto'))
            return send_file(buf, mimetype=XLSX, as_attachment=True, download_name=nome)
        buf, nome = _gerar_xlsx(linhas, params, tipo, str(corpo.get('arquivo') or '')[:120], coleta, so_aptos)
        return send_file(buf, mimetype=XLSX, as_attachment=True, download_name=nome)
    except Exception as exc:
        return _erro(exc)


@app.errorhandler(413)
def _grande(_):
    return jsonify(ok=False, error='Arquivo grande demais (limite de 12 MB).'), 413


# ---------------------------------------------------------------- aba Perguntas
def _conta_valida(c):
    conta = c.get('conta')
    if conta not in fontes.CONTAS:
        raise envios.ArquivoInvalido('Escolha a conta do Mercado Livre.')
    return conta


@app.post('/api/perguntas/listar')
def api_perguntas_listar():
    """Somente leitura."""
    try:
        c = request.get_json(silent=True) or {}
        dias = c.get('dias')
        if dias not in (None, 7, 15, 30, 60, 90):
            raise envios.ArquivoInvalido('Período inválido.')
        return jsonify(ok=True, **perguntas.listar(_conta_valida(c), c.get('situacao', 'a_responder'), dias, c.get('detalhes') is not False))
    except Exception as exc:
        return _erro_leitura(exc)


@app.post('/api/perguntas/detalhes')
def api_perguntas_detalhes():
    """Somente leitura: anúncio (título, SKU, preço, foto) e apelido do comprador, para completar a lista já na tela."""
    try:
        c = request.get_json(silent=True) or {}
        return jsonify(ok=True, **perguntas.detalhes(_conta_valida(c), c.get('mlbs'), c.get('compradores')))
    except Exception as exc:
        return _erro_leitura(exc)


@app.post('/api/perguntas/prazo')
def api_perguntas_prazo():
    """Somente leitura."""
    try:
        return jsonify(ok=True, **perguntas.prazo(_conta_valida(request.get_json(silent=True) or {})))
    except Exception as exc:
        return _erro_leitura(exc)


@app.post('/api/perguntas/sugerir')
def api_perguntas_sugerir():
    """A IA escreve um rascunho; nada é enviado ao Mercado Livre. Com `orientacao`, guarda o ensinamento na aba Aprendizado IA da planilha."""
    try:
        c = request.get_json(silent=True) or {}
        conta, pid = sugestao.validar(c)
        texto, escopo = aprendizado.validar_orientacao(c)
        r = sugestao.sugerir(conta, pid, texto, escopo, str(c.get('anterior') or ''))
        return jsonify(ok=True, somente_leitura=not r['guardada'], conta=conta, **r)
    except Exception as exc:
        return _erro_leitura(exc)


@app.post('/api/perguntas/aprender')
def api_perguntas_aprender():
    """Depois de um envio confirmado: guarda na planilha a pergunta e a resposta publicadas (relidas no Mercado Livre)."""
    try:
        c = request.get_json(silent=True) or {}
        conta, pid = sugestao.validar(c)
        return jsonify(ok=True, origem=sugestao.aprender(conta, pid, c.get('rascunho')))
    except Exception as exc:
        return _erro_leitura(exc)


@app.post('/api/perguntas/aprendizado')
def api_perguntas_aprendizado():
    """Somente leitura: quantas orientações a IA já tem e quantos rascunhos foram enviados sem mudança."""
    try:
        return jsonify(ok=True, somente_leitura=True, **aprendizado.placar(aprendizado.ler()))
    except Exception as exc:
        return _erro_leitura(exc)


@app.post('/api/perguntas/esquecer')
def api_perguntas_esquecer():
    """Desliga uma orientação (coluna Ativo = Não). A linha continua na planilha e pode ser religada lá."""
    try:
        aprendizado.esquecer((request.get_json(silent=True) or {}).get('id'))
        return jsonify(ok=True)
    except Exception as exc:
        return _erro_leitura(exc)


@app.post('/api/conhecimento/ler')
def api_conhecimento_ler():
    """SOMENTE LEITURA: o que a planilha de conhecimento diz de cada SKU (família, regras especiais, base de conhecimento)."""
    try:
        return jsonify(ok=True, somente_leitura=True, skus=conhecimento.ler((request.get_json(silent=True) or {}).get('skus'))['skus'])
    except Exception as exc:
        return _erro_leitura(exc)


@app.post('/api/perguntas/responder')
def api_perguntas_responder():
    """Envia UMA resposta. Relê a pergunta na hora e confere depois."""
    try:
        conta, pid, texto = perguntas.validar_resposta(request.get_json(silent=True) or {})
        tk = fontes.token(conta)
        r = perguntas.responder(conta, tk, fontes._vendedor(conta, tk), pid, texto)
        log.info('RESPOSTA %s %s: %s', conta, pid, r['status'])
        return jsonify(ok=True, somente_leitura=False, **r)
    except Exception as exc:
        return _erro_fonte(exc)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', '5000')), debug=False)


# ------------------------------------------------------------------ Vendas do dia (lucro por venda)
CONTAS_VENDAS = fontes.CONTAS + (shopee.CONTA,)      # a Vendas do dia mostra ML19, ML44 e a loja da Shopee
_CAMPOS_TXT = ('conta', 'pedido', 'data', 'mlb', 'sku', 'titulo', 'grupo', 'logistica', 'status_envio', 'substatus', 'status_rotulo', 'obs', 'meta_origem', 'pack_id', 'envio_id', 'pedido_upseller', 'limite_envio', 'limite_dt', 'sku_orig', 'frete_editado', 'anuncio', 'pacotes', 'pacote_num', 'envios_venda', 'pedidos_venda')


def _params_vendas(c):
    try:
        return vendas.validar_parametros((c or {}).get('parametros'))
    except vendas.ParametroInvalido as exc:
        raise envios.ArquivoInvalido(str(exc))


def _expira_ate(horas):
    """Limite do filtro "expira em até X horas" (None = sem filtro; 0 = só os já vencidos)."""
    if horas is None or horas == '':
        return None
    if isinstance(horas, bool) or not isinstance(horas, int) or horas not in (0, 2, 4, 6, 8, 12, 16, 24):
        raise envios.ArquivoInvalido('Horas do prazo inválidas.')
    return datetime.now(FUSO) + timedelta(hours=horas)


@app.post('/api/vendas/pedidos')
def api_vendas_pedidos():
    try:
        c = request.get_json(silent=True) or {}
        if c.get('conta') not in CONTAS_VENDAS:
            raise envios.ArquivoInvalido('Escolha a conta.')
        de, ate = _data(c.get('de')), _data(c.get('ate'))
        if ate < de or (ate - de).days > 31:
            raise envios.ArquivoInvalido('Período inválido (máximo de 31 dias por consulta).')
        off = c.get('offset', 0)
        if not isinstance(off, int) or isinstance(off, bool) or not 0 <= off <= 20000:
            raise envios.ArquivoInvalido('Posição inválida.')
        etapa = c.get('etapa', 'todos')
        if etapa not in fontes.ETAPAS_ENVIO:
            raise envios.ArquivoInvalido('Etapa do envio inválida.')
        prazo, hoje = c.get('prazo', ''), datetime.now(FUSO).strftime('%Y-%m-%d')
        if prazo not in ('', 'hoje', 'proximos', 'atrasadas'):
            raise envios.ArquivoInvalido('Prazo inválido.')
        expira = _expira_ate(c.get('expira_horas'))
        if prazo == 'atrasadas' and c['conta'] == shopee.CONTA:
            raise envios.ArquivoInvalido('A lista "Atrasadas" é só do Mercado Livre.')
        if c['conta'] == shopee.CONTA:            # Shopee: todos os pedidos a enviar de uma vez (são poucos), com a renda real
            if off:
                return jsonify(ok=True, itens=[], total=0, proximo=off, concluido=True)
            return jsonify(ok=True, **shopee.pedidos_vendas(etapa, hoje if prazo == 'hoje' else None, hoje if prazo == 'proximos' else None, expira))
        r = fontes.pedidos_financeiros(c['conta'], de.strftime('%Y-%m-%d'), ate.strftime('%Y-%m-%d'), off, somente_a_enviar=c.get('somente_a_enviar') is True, etapa=etapa,
                                       vence_ate=hoje if prazo == 'hoje' else None, vence_apos=hoje if prazo == 'proximos' else None, expira_ate=expira,
                                       atraso_antes=hoje if prazo == 'atrasadas' else None)
        return jsonify(ok=True, **r)
    except Exception as exc:
        return _erro_leitura(exc)


@app.post('/api/vendas/espelho')
def api_vendas_espelho():
    """SOMENTE LEITURA: vendas a enviar da cópia guardada no servidor (só ML). Responde na hora; o que está velho é relido em segundo plano.

    `versao` = a da última resposta: se nada mudou volta `igual: true`, sem as linhas."""
    try:
        c = request.get_json(silent=True) or {}
        contas = c.get('contas')
        if not isinstance(contas, list) or not contas or len(contas) > 2 or any(x not in fontes.CONTAS for x in contas) or len(set(contas)) != len(contas):
            raise envios.ArquivoInvalido('Escolha a conta do Mercado Livre (ML19 ou ML44).')
        etapa, prazo, hoje = c.get('etapa', 'todos'), c.get('prazo', ''), datetime.now(FUSO).strftime('%Y-%m-%d')
        if etapa not in fontes.ETAPAS_ENVIO:
            raise envios.ArquivoInvalido('Etapa do envio inválida.')
        if prazo not in ('', 'hoje', 'proximos', 'atrasadas'):
            raise envios.ArquivoInvalido('Prazo inválido.')
        situacao = espelho.situacao(contas, c.get('forcar') is True)
        saida = {'contas': situacao, 'pronto': all(s['pronto'] for s in situacao.values())}
        if saida['pronto']:
            saida['versao'] = '|'.join([hoje, prazo, etapa] + [k + s['versao'] for k, s in situacao.items()])
            saida['igual'] = saida['versao'] == c.get('versao')
            if not saida['igual']:
                saida['itens'] = espelho.linhas(contas, etapa, vence_ate=hoje if prazo == 'hoje' else None, vence_apos=hoje if prazo == 'proximos' else None,
                                                atraso_antes=hoje if prazo == 'atrasadas' else None)
        return jsonify(ok=True, somente_leitura=True, **saida)
    except Exception as exc:
        return _erro_leitura(exc)


def _conta_da_loja(nome):
    n = str(nome or '')
    if 'shopee' in n.lower():
        return shopee.CONTA
    return 'ML19' if '19' in n else ('ML44' if '44' in n else '')


def _num_pedido(v):
    """(número, conta sugerida pelo formato) de uma célula: ML = só dígitos (12+); Shopee = 6 dígitos + 8 letras/números."""
    import re
    if isinstance(v, float) and v == int(v):
        v = int(v)                    # número gravado como número: sem ".0" e sem notação científica
    t = str(v if v is not None else '').strip().upper()
    if shopee.numero_valido(t):
        return t, shopee.CONTA
    if len(t) >= 12 and t.isdigit():
        return t, ''
    return '', ''


def _venda_mae(rows, cols):
    """Venda "mãe" que o UpSeller guarda quando o ML separa a venda em pacotes: itens (SKU, anúncio, preço, quantidade) e os
    valores da venda toda (tarifa, frete do vendedor). Vem da planilha do UpSeller; campo vazio fica None (nunca vira zero)."""
    def cel(lin, k):
        i = cols.get(k)
        return lin[i] if i is not None and i < len(lin) else None

    def num(v):
        try:
            return float(str(v).replace(',', '.').strip()) if v is not None and str(v).strip() != '' else None
        except ValueError:
            return None
    itens = []
    for lin in rows:
        q, preco = num(cel(lin, 'qtd. do produto')), num(cel(lin, 'preço de produto'))
        mlb = str(cel(lin, 'id do anúncio') or '').strip()
        if q and q > 0 and preco is not None and mlb:
            itens.append({'mlb': mlb[:20], 'sku': str(cel(lin, 'sku') or '').strip()[:80], 'titulo': str(cel(lin, 'nome do anúncio') or '')[:200], 'quantidade': int(q), 'preco': round(preco, 2)})
    topo = next((l for l in rows if num(cel(l, 'valor do pedido')) is not None), None)         # valores da venda inteira ficam na 1ª linha
    if not itens or topo is None:
        return None
    comissao, frete_total, frete_comprador = num(cel(topo, 'comissão total')), num(cel(topo, 'total de frete')), num(cel(topo, 'frete do comprador'))
    frete = None if frete_total is None else round(max(0.0, abs(frete_total) - abs(frete_comprador or 0.0)), 2)        # parte do vendedor (confere com o "Lucro Estimado" do UpSeller)
    return {'data': str(cel(topo, 'hora do pedido') or '')[:16], 'itens': itens, 'tarifa': None if comissao is None else round(abs(comissao), 2), 'frete': frete}


@app.post('/api/vendas/upseller-ler')
def api_vendas_upseller_ler():
    """Lê a planilha exportada do UpSeller e devolve os números de pedido (e a conta, se a loja disser). Só leitura."""
    try:
        import re
        from openpyxl import load_workbook
        arq, _ = _arquivo('planilha')
        ws = load_workbook(arq, read_only=True, data_only=True).worksheets[0]
        ws.reset_dimensions()                 # planilhas exportadas (Google/UpSeller) às vezes declaram tamanho errado e o Excel "acaba" na 1ª linha
        linhas = ws.iter_rows(values_only=True)
        cab, i_ped = (), None
        for _ in range(15):                   # o cabeçalho costuma ser a 1ª linha; procura nas primeiras
            cab = next(linhas, None) or ()
            norm = [re.sub(r'\s+', ' ', str(v or '')).strip().lower() for v in cab]
            i_ped = next((i for i, v in enumerate(norm) if 'pedido da plataforma' in v), None)
            if i_ped is not None:
                break
        i_loja = next((i for i, v in enumerate(norm) if v.startswith('nome da loja')), None)
        i_est = next((i for i, v in enumerate(norm) if v.startswith('estado do pedido')), None)
        i_canc = next((i for i, v in enumerate(norm) if 'cancelado' in v and ('pós' in v or 'pos' in v)), None)     # "Pós-venda/Cancelado/Devolvido"
        col = lambda nome: next((i for i, v in enumerate(norm) if v == nome), None)
        cols = {k: col(k) for k in ('valor do pedido', 'comissão total', 'total de frete', 'frete do comprador', 'hora do pedido', 'sku', 'id do anúncio', 'nome do anúncio', 'preço de produto', 'qtd. do produto')}
        if i_ped is None:
            raise envios.ArquivoInvalido('Não achei a coluna "Nº de Pedido da Plataforma". Use a planilha exportada do UpSeller (Pedidos > Exportar).')

        vistos, saida, por_num = set(), [], {}
        total = outras = repetidos = 0
        for lin in linhas:
            if len(saida) >= 5000:
                break
            if i_ped >= len(lin) or lin[i_ped] is None or str(lin[i_ped]).strip() == '':
                continue
            total += 1
            num, conta_num = _num_pedido(lin[i_ped])
            if not num:
                outras += 1                       # não é número do Mercado Livre nem da Shopee
                continue
            por_num.setdefault(num, []).append(lin)
            if num in vistos:
                repetidos += 1
                continue
            vistos.add(num)
            canc = i_canc is not None and i_canc < len(lin) and 'cancel' in str(lin[i_canc] or '').lower()
            saida.append({'pedido': num, 'cancelado': canc, 'conta': conta_num or (_conta_da_loja(lin[i_loja]) if i_loja is not None and i_loja < len(lin) else ''),
                          'estado': str(lin[i_est] or '')[:40] if i_est is not None and i_est < len(lin) else ''})
        for p in saida:
            if p['cancelado'] and p['conta'] != shopee.CONTA:
                p['mae'] = _venda_mae(por_num.get(p['pedido'], []), cols)
        if not saida:
            raise envios.ArquivoInvalido('A planilha não tem nenhum número de pedido.')
        return jsonify(ok=True, pedidos=saida, linhas=total, outras_lojas=outras, repetidos=repetidos)
    except Exception as exc:
        return _erro(exc)


@app.post('/api/vendas/diagnostico-pedidos')
def api_vendas_diagnostico():
    """Por que estes pedidos (até 8 por vez) não apareceram na lista? Consulta o Mercado Livre, só leitura."""
    try:
        c = request.get_json(silent=True) or {}
        lista = c.get('pedidos')
        if not isinstance(lista, list) or not 1 <= len(lista) <= 8:
            raise envios.ArquivoInvalido('Envie de 1 a 8 pedidos por vez.')
        etapa = c.get('etapa', 'todos')
        if etapa not in fontes.ETAPAS_ENVIO:
            raise envios.ArquivoInvalido('Etapa do envio inválida.')
        prazo, hoje = c.get('prazo', ''), datetime.now(FUSO).strftime('%Y-%m-%d')
        if prazo not in ('', 'hoje', 'proximos'):
            raise envios.ArquivoInvalido('Prazo inválido.')
        de = _data(c.get('de')).strftime('%Y-%m-%d') if c.get('de') else None
        ate = _data(c.get('ate')).strftime('%Y-%m-%d') if c.get('ate') else None
        alvos, da_shopee = [], []
        for p in lista:
            num = str((p or {}).get('pedido') or '').strip().upper() if isinstance(p, dict) else ''
            if shopee.numero_valido(num):
                da_shopee.append(num)
                continue
            if not num.isdigit() or not 12 <= len(num) <= 20:
                raise envios.ArquivoInvalido('Número de pedido inválido.')
            alvos.append((str(p.get('conta') or ''), num))
        enviar = c.get('somente_a_enviar') is True
        expira = _expira_ate(c.get('expira_horas')) if enviar else None
        res_shopee = []
        if da_shopee:
            try:
                res_shopee = shopee.diagnosticar(da_shopee, etapa if enviar else 'todos', hoje if enviar and prazo == 'hoje' else None, hoje if enviar and prazo == 'proximos' else None, expira)
            except fontes.FonteIndisponivel as exc:
                res_shopee = [{'pedido': n, 'conta': shopee.CONTA, 'situacao': '', 'motivo': 'Não consegui consultar a Shopee agora (%s)' % str(exc)[:120]} for n in da_shopee]
        if not alvos:
            return jsonify(ok=True, resultados=res_shopee)
        f = lambda a: fontes.diagnosticar_pedido(a[0], a[1], etapa if enviar else 'todos', hoje if enviar and prazo == 'hoje' else None, hoje if enviar and prazo == 'proximos' else None, de, ate, expira)
        with ThreadPoolExecutor(max_workers=len(alvos)) as ex:
            return jsonify(ok=True, resultados=list(ex.map(f, alvos)) + res_shopee)
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/vendas/pedidos-por-numero')
def api_vendas_pedidos_por_numero():
    """Traz para a lista os pedidos do UpSeller que a busca não trouxe (até 8 por vez). Só leitura."""
    try:
        c = request.get_json(silent=True) or {}
        lista = c.get('pedidos')
        if not isinstance(lista, list) or not 1 <= len(lista) <= 8:
            raise envios.ArquivoInvalido('Envie de 1 a 8 pedidos por vez.')
        por_conta = {}
        for p in lista:
            num = str((p or {}).get('pedido') or '').strip().upper() if isinstance(p, dict) else ''
            if shopee.numero_valido(num):
                por_conta.setdefault(shopee.CONTA, []).append(num)
                continue
            if not num.isdigit() or not 12 <= len(num) <= 20:
                raise envios.ArquivoInvalido('Número de pedido inválido.')
            conta = str(p.get('conta') or '')
            por_conta.setdefault('' if conta == shopee.CONTA else conta, []).append(num)
        itens, ignorados = [], []
        for conta, nums in por_conta.items():
            r = shopee.pedidos_por_numero(nums) if conta == shopee.CONTA else fontes.pedidos_por_numero(conta, nums)
            itens += r['itens']; ignorados += r['ignorados']
        return jsonify(ok=True, itens=itens, ignorados=ignorados)
    except Exception as exc:
        return _erro_leitura(exc)


@app.post('/api/vendas/impostos')
def api_vendas_impostos():
    """Imposto/embalagem (%) da aba TaxasML por conta. Falha de uma conta não derruba as outras."""
    try:
        c = request.get_json(silent=True) or {}
        contas = c.get('contas')
        if not isinstance(contas, list) or not 1 <= len(contas) <= 3 or not all(x in CONTAS_VENDAS for x in contas):
            raise envios.ArquivoInvalido('Contas inválidas.')
        ok, erros = {}, {}
        for conta in contas:
            try:
                ok[conta] = shopee.imposto_pct() if conta == shopee.CONTA else fontes.impostos_conta(conta)
            except fontes.FonteIndisponivel as exc:
                erros[conta] = str(exc)
        return jsonify(ok=True, impostos=ok, erros=erros)
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/vendas/cadastro')
def api_vendas_cadastro():
    try:
        c = request.get_json(silent=True) or {}
        skus = c.get('skus')
        if not isinstance(skus, list) or not 1 <= len(skus) <= 100 or not all(isinstance(x, str) and len(x) <= 80 for x in skus):
            raise envios.ArquivoInvalido('Lista de SKUs inválida.')
        return jsonify(ok=True, cadastro=fontes.cadastro(skus))
    except Exception as exc:
        return _erro_leitura(exc)


@app.post('/api/vendas/calcular')
def api_vendas_calcular():
    try:
        c = request.get_json(silent=True) or {}
        params = _params_vendas(c)
        bruto, cad = c.get('linhas'), c.get('cadastro')
        if not isinstance(bruto, list) or len(bruto) > 20000 or not isinstance(cad, dict):
            raise envios.ArquivoInvalido('Dados inválidos.')
        linhas = [{k: (str(r.get(k) or '')[:200] if k in _CAMPOS_TXT else _num(r.get(k))) for k in _CAMPOS_TXT + ('quantidade', 'venda', 'tarifa', 'frete', 'preco_ml', 'frete_orig')} for r in bruto if isinstance(r, dict)]
        cadastro = {str(k): {'custo': _num(v.get('custo')), 'margem': _num(v.get('margem')), 'margem_full': _num(v.get('margem_full'))} for k, v in cad.items() if isinstance(v, dict)}
        analisadas, resumo = vendas.calcular(linhas, cadastro, params)
        return jsonify(ok=True, linhas=analisadas, resumo=resumo)
    except Exception as exc:
        return _erro(exc)


def _linhas_vendas(c):
    """Linhas vindas da tela, recalculadas aqui (o lucro nunca é aceito pronto) e com a marca 'não enviar'."""
    params = _params_vendas(c)
    bruto = c.get('linhas')
    if not isinstance(bruto, list) or not 1 <= len(bruto) <= 20000:
        raise envios.ArquivoInvalido('Nada para exportar.')
    saida = []
    for r in bruto:
        if not isinstance(r, dict):
            raise envios.ArquivoInvalido('Dados inválidos.')
        base = {k: (str(r.get(k) or '')[:200] if k in _CAMPOS_TXT else _num(r.get(k))) for k in _CAMPOS_TXT + ('quantidade', 'venda', 'tarifa', 'frete', 'frete_orig')}
        meta = _num(r.get('meta'))
        cad = {'custo': _num(r.get('custo_unit')), 'margem': meta, 'margem_full': meta}
        a = vendas.analisar(base, cad, params)
        a['meta_origem'] = base['meta_origem'] or a['meta_origem']
        a['nao_enviar'] = r.get('nao_enviar') is True
        saida.append(a)
    vendas.fechar_vendas(saida)
    return saida, params


def _periodo(c):
    return str(c.get('periodo') or '')[:60]


def _motivo_nao_enviar(l):
    if l['classe'] == 'prejuizo':
        return 'Prejuízo de R$ %.2f (margem %.2f%%)' % (-l['lucro'], l['margem'])
    if l['classe'] == 'abaixo':
        return 'Margem %.2f%% abaixo do mínimo de %.2f%%' % (l['margem'], l['meta'])
    if l['classe'] == 'dentro':
        return 'Marcado pelo operador (margem %.2f%%)' % l['margem']
    return 'Marcado pelo operador (%s)' % (l['pendencias'] or 'sem dados')


CAB_DIA = ['Não enviar', 'Situação', 'Prejuízo / deixou de ganhar (R$)', 'Conta', 'Pedido', 'Data', 'SKU', 'Status do envio', 'MLB', 'Produto', 'Qtd', 'Venda (R$)', 'Tarifa ML (R$)',
           'Frete vendedor (R$)', 'Repasse (R$)', 'Imposto (R$)', 'Custo total (R$)', 'Lucro (R$)', 'Margem real (%)', 'Margem mínima (%)', 'Tipo de envio', 'Observação']
ENVIO_ROTULO = {'a_enviar': 'A enviar', 'enviado': 'Já enviado', 'full': 'Full'}


def _linha_dia(l):
    return [_seguro('SIM' if l['nao_enviar'] else ''), vendas.ROTULOS[l['classe']], l['perda'] or None, l['conta'], l['pedido'], l['data'], _seguro(l['sku']), _seguro(l['status_rotulo']), l['mlb'],
            _seguro(l['titulo']), l['quantidade'], l['venda'], l['tarifa'], l['frete'], l['repasse'], l['imposto'], l['custo_total'], l['lucro'], l['margem'], l['meta'],
            ENVIO_ROTULO.get(l['grupo'], l['grupo']), _seguro(l['pendencias'] or l['obs'])]


CAB_NAO = ['Pedido', 'Conta', 'Data', 'SKU', 'Status do envio', 'MLB', 'Produto', 'Qtd', 'Venda (R$)', 'Lucro (R$)', 'Margem real (%)', 'Margem mínima (%)', 'Prejuízo / deixou de ganhar (R$)', 'Motivo']


def _linha_nao(l):
    return [l['pedido'], l['conta'], l['data'], _seguro(l['sku']), _seguro(l['status_rotulo']), l['mlb'], _seguro(l['titulo']), l['quantidade'], l['venda'], l['lucro'], l['margem'], l['meta'],
            l['perda'] or None, _motivo_nao_enviar(l)]


def _resumo_linhas(linhas, params, periodo):
    r = vendas.resumo(linhas)
    return [['Período', periodo], ['Gerado em', datetime.now(FUSO).strftime('%d/%m/%Y %H:%M')], ['Vendas analisadas (itens)', r['linhas']], ['Unidades', r['unidades']],
            ['Dentro da margem', r['dentro']], ['Abaixo da margem', r['abaixo']], ['Prejuízo', r['prejuizo']], ['Sem dados', r['sem_dados']],
            ['Vendido, só com dados (R$)', r['venda']], ['Lucro, só com dados (R$)', r['lucro']], ['Prejuízo total (R$)', r['prejuizo_rs']], ['Deixou de ganhar nas abaixo da margem (R$)', r['deixou_rs']], ['Marcados para não enviar', sum(1 for l in linhas if l['nao_enviar'])],
            ['Imposto (% da venda)', ('%s (digitado na tela)' % float(params['imposto_pct'])) if params['imposto_pct'] is not None else 'da planilha (aba TaxasML, por conta e Full/normal)'], ['Margem mínima padrão (%)', float(params['margem_padrao'])],
            ['Regra', 'Lucro = venda − tarifa ML − frete − imposto − custo. Margem = lucro ÷ custo. Dado ausente não entra na conta ("Sem dados").']]


@app.post('/api/vendas/exportar')
def api_vendas_exportar():
    try:
        c = request.get_json(silent=True) or {}
        linhas, params = _linhas_vendas(c)
        tipo = c.get('tipo')
        periodo = _periodo(c)
        if tipo == 'nao_enviar':
            marcadas = [l for l in linhas if l['nao_enviar']]
            if not marcadas:
                raise envios.ArquivoInvalido('Marque pelo menos uma venda para não enviar.')
            buf = _gerar_xlsx_vendas('Não enviar', CAB_NAO, [_linha_nao(l) for l in marcadas], [8, 8, 17, 22, 20, 15, 50, 6, 12, 12, 12, 12, 16, 60], (8, 9, 10, 11, 12, 13), _resumo_linhas(linhas, params, periodo))
            nome = 'nao_enviar_%s.xlsx' % datetime.now(FUSO).strftime('%Y-%m-%d_%H%M')
        elif tipo == 'prejuizo':
            # prejuízo primeiro (maior perda antes), depois abaixo da margem (quem mais deixou de ganhar antes)
            neg = sorted([l for l in linhas if l['classe'] in ('prejuizo', 'abaixo')], key=lambda l: (l['classe'] != 'prejuizo', -l['perda']))
            if not neg:
                raise envios.ArquivoInvalido('Nenhuma venda com prejuízo ou abaixo da margem nesta lista.')
            buf = _gerar_xlsx_vendas('Prejuízo e abaixo da margem', CAB_DIA, [_linha_dia(l) for l in neg], [10, 17, 16, 7, 17, 16, 20, 20, 15, 46, 5, 11, 11, 11, 11, 11, 12, 11, 10, 10, 11, 50], (3, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20), _resumo_linhas(linhas, params, periodo))
            nome = 'prejuizo_e_abaixo_da_margem_%s.xlsx' % datetime.now(FUSO).strftime('%Y-%m-%d_%H%M')
        elif tipo == 'selecionadas':
            if not linhas:
                raise envios.ArquivoInvalido('Marque pelo menos uma venda na coluna "Excel".')
            buf = _gerar_xlsx_vendas('Vendas selecionadas', CAB_DIA, [_linha_dia(l) for l in sorted(linhas, key=lambda l: ({'sem_dados': 0, 'prejuizo': 1, 'abaixo': 2}.get(l['classe'], 3), -(l['perda'] or 0)))], [10, 17, 16, 7, 17, 16, 20, 20, 15, 46, 5, 11, 11, 11, 11, 11, 12, 11, 10, 10, 11, 50], (3, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20), _resumo_linhas(linhas, params, periodo))
            nome = 'vendas_selecionadas_%s.xlsx' % datetime.now(FUSO).strftime('%Y-%m-%d_%H%M')
        elif tipo == 'dia':
            buf = _gerar_xlsx_vendas('Vendas do dia', CAB_DIA, [_linha_dia(l) for l in linhas], [10, 17, 16, 7, 17, 16, 20, 20, 15, 46, 5, 11, 11, 11, 11, 11, 12, 11, 10, 10, 11, 50], (3, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20), _resumo_linhas(linhas, params, periodo))
            nome = 'vendas_do_dia_%s.xlsx' % datetime.now(FUSO).strftime('%Y-%m-%d_%H%M')
        else:
            raise envios.ArquivoInvalido('Tipo de relatório inválido.')
        return send_file(buf, mimetype=XLSX, as_attachment=True, download_name=nome)
    except Exception as exc:
        return _erro(exc)


def _gerar_xlsx_vendas(titulo, cab, linhas, larguras, colunas_num, resumo):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook(); ws = wb.active; ws.title = titulo
    ws.append(cab)
    for l in linhas:
        ws.append(l)
    for c in ws[1]:
        c.font = Font(name='Arial', bold=True, color='FFFFFF'); c.fill = PatternFill('solid', fgColor='1F3A5F'); c.alignment = Alignment(wrap_text=True, vertical='center')
    vermelho, ambar = PatternFill('solid', fgColor='FDEAEA'), PatternFill('solid', fgColor='FFF4D6')
    for linha in ws.iter_rows(min_row=2):
        for c in linha:
            c.font = Font(name='Arial', size=10)
        for i in colunas_num:
            if isinstance(linha[i - 1].value, float):
                linha[i - 1].number_format = '#,##0.00'
        sit = str(linha[1].value or '')
        if sit == 'Prejuízo':
            linha[1].fill = vermelho
        elif sit in ('Abaixo da margem', 'Sem dados'):
            linha[1].fill = ambar
        if linha[0].value == 'SIM':
            linha[0].font = Font(name='Arial', size=10, bold=True, color='B4232A')
    for i, w in enumerate(larguras, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = 'A2'; ws.auto_filter.ref = ws.dimensions
    ws2 = wb.create_sheet('Resumo')
    for linha in resumo:
        ws2.append([linha[0], _seguro(linha[1]) if isinstance(linha[1], str) else linha[1]])
    for linha in ws2.iter_rows():
        linha[0].font = Font(name='Arial', bold=True); linha[1].font = Font(name='Arial')
    ws2.column_dimensions['A'].width = 32; ws2.column_dimensions['B'].width = 90
    buf = BytesIO(); wb.save(buf); buf.seek(0)
    return buf




@app.post('/api/vendas/etiquetas-marcar')
def api_vendas_etiquetas_marcar():
    """Anota na planilha que a etiqueta do pedido foi GERADA ou CANCELADA. Escreve só na planilha (nada muda no Mercado Livre)."""
    try:
        c = request.get_json(silent=True) or {}
        situacao = c.get('situacao')
        if situacao not in ('GERADA', 'CANCELADA'):
            raise envios.ArquivoInvalido('Situação da etiqueta inválida.')
        bruto = c.get('registros')
        if not isinstance(bruto, list) or not 1 <= len(bruto) <= 200:
            raise envios.ArquivoInvalido('Marque de 1 a 200 vendas por vez.')
        regs = []
        for r in bruto:
            if not isinstance(r, dict) or r.get('conta') not in CONTAS_VENDAS or not str(r.get('pedido') or '').strip():
                raise envios.ArquivoInvalido('Venda inválida na lista.')
            regs.append({'conta': r['conta'], 'pedido': str(r['pedido']).strip()[:30], 'envio_id': str(r.get('envio_id') or '')[:30], 'sku': str(r.get('sku') or '')[:200],
                         'quantidade': _num(r.get('quantidade')), 'situacao': situacao})
        return jsonify(ok=True, **fontes.etiquetas_registrar(regs))
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/vendas/etiquetas-ler')
def api_vendas_etiquetas_ler():
    """Lê da planilha quais pedidos já tiveram etiqueta gerada/cancelada. Somente leitura."""
    try:
        c = request.get_json(silent=True) or {}
        if c.get('conta') not in CONTAS_VENDAS:
            raise envios.ArquivoInvalido('Escolha a conta.')
        ped = c.get('pedidos')
        if not isinstance(ped, list) or len(ped) > 600:
            raise envios.ArquivoInvalido('Lista de pedidos inválida.')
        return jsonify(ok=True, etiquetas=fontes.etiquetas_ler(c['conta'], [str(p)[:30] for p in ped if str(p).strip()]))
    except Exception as exc:
        return _erro_leitura(exc)


# ------------------------------------------------------------------ Preço necessário e atualização de preço no ML
def _imposto_item(x, params):
    """Imposto (%) do item: o que a tela usou na conta dele; se não vier, o digitado. Sem nenhum dos dois, recusa."""
    v = _decimal_ou_none(x.get('imposto_pct'))
    if v is None:
        v = params.get('imposto_pct')
    if v is None or not 0 <= v < 60:
        raise envios.ArquivoInvalido('Imposto não informado (planilha TaxasML indisponível). Digite o imposto na tela.')
    return v


def _decimal_ou_none(v):
    try:
        d = precos.D(str(v))
    except Exception:
        return None
    return d if d.is_finite() else None


def _preco_alvo_shopee(itens, params):
    """{chave: análise} do preço necessário na Shopee (chave = item_modelo)."""
    pedidos = []
    for x in itens:
        ch = str((x or {}).get('mlb') or '').strip() if isinstance(x, dict) else ''
        try:
            shopee.separar(ch)
        except shopee.Bloqueio as exc:
            raise envios.ArquivoInvalido(str(exc))
        pedidos.append((ch, _decimal_ou_none(x.get('custo')), _decimal_ou_none(x.get('meta')), _imposto_item(x, params)))

    def um(p):
        ch, custo, meta, imposto = p
        try:
            return ch, shopee.analisar_preco(ch, custo, meta, imposto)
        except shopee.Bloqueio as exc:
            return ch, {'mlb': ch, 'acao': 'bloqueado', 'mensagem': str(exc)}
        except Exception as exc:
            log.exception('Falha ao calcular o preço Shopee de %s', ch)
            return ch, {'mlb': ch, 'acao': 'bloqueado', 'mensagem': 'Não consegui calcular agora (%s)' % str(exc)[:80]}
    with ThreadPoolExecutor(max_workers=6) as ex:
        return dict(ex.map(um, pedidos))


@app.post('/api/vendas/preco-alvo')
def api_vendas_preco_alvo():
    """Preço necessário para chegar na margem, por anúncio (somente leitura)."""
    try:
        c = request.get_json(silent=True) or {}
        if c.get('conta') not in CONTAS_VENDAS:
            raise envios.ArquivoInvalido('Escolha a conta.')
        itens = c.get('itens')
        if not isinstance(itens, list) or not 1 <= len(itens) <= 6:
            raise envios.ArquivoInvalido('Envie de 1 a 6 anúncios por vez.')
        params = _params_vendas(c)
        if c['conta'] == shopee.CONTA:
            return jsonify(ok=True, somente_leitura=True, resultados=_preco_alvo_shopee(itens, params))
        pedidos = []
        for x in itens:
            mlb = str((x or {}).get('mlb') or '').strip().upper() if isinstance(x, dict) else ''
            if not fontes._MLB.match(mlb):
                raise envios.ArquivoInvalido('Anúncio inválido.')
            pedidos.append((mlb, _decimal_ou_none(x.get('custo')), _decimal_ou_none(x.get('meta')), _imposto_item(x, params)))
        tk = fontes.token(c['conta'])
        vendedor = fontes._vendedor(c['conta'], tk)

        def um(p):
            mlb, custo, meta, imposto = p
            try:
                return mlb, precos.analisar(tk, vendedor, precos.buscar_item(tk, mlb), custo, meta, imposto)
            except precos.Bloqueio as exc:
                return mlb, {'mlb': mlb, 'acao': 'bloqueado', 'mensagem': str(exc)}
            except Exception as exc:
                log.exception('Falha ao calcular o preço de %s', mlb)
                return mlb, {'mlb': mlb, 'acao': 'bloqueado', 'mensagem': 'Não consegui calcular agora (%s)' % str(exc)[:60]}
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=6) as ex:
            res = dict(ex.map(um, pedidos))
        return jsonify(ok=True, somente_leitura=True, resultados=res)
    except Exception as exc:
        return _erro_fonte(exc)


def _preco_aplicar_shopee(itens, params, liberar):
    """Altera o preço na Shopee (uma variação por item). Recalcula tudo na hora e nunca confia no que o navegador mostrou."""
    pedidos, vistos = [], set()
    for x in itens:
        if not isinstance(x, dict):
            raise envios.ArquivoInvalido('Item inválido.')
        ch = str(x.get('mlb') or '').strip()
        custo, meta = _decimal_ou_none(x.get('custo')), _decimal_ou_none(x.get('meta'))
        visto_atual, visto_novo = _decimal_ou_none(x.get('preco_atual_visto')), _decimal_ou_none(x.get('preco_novo_visto'))
        try:
            shopee.separar(ch)
        except shopee.Bloqueio as exc:
            raise envios.ArquivoInvalido(str(exc))
        if ch in vistos or None in (custo, meta, visto_atual, visto_novo) or visto_atual <= 0 or visto_novo <= 0:
            raise envios.ArquivoInvalido('Item inválido ou repetido.')
        vistos.add(ch)
        pedidos.append((ch, custo, meta, _imposto_item(x, params), visto_atual, visto_novo))
    resultados = []
    for ch, custo, meta, imposto, va, vn in pedidos:
        r = shopee.aplicar_preco(ch, custo, meta, imposto, va, vn, liberar)
        log.info('PREÇO SHOPEE %s: %s %s', ch, r['status'], r.get('mensagem'))
        resultados.append(r)
    return jsonify(ok=True, conta=shopee.CONTA, somente_leitura=False, resultados=resultados, atualizados=sum(r['status'] == 'OK' for r in resultados))


@app.post('/api/vendas/preco-aplicar')
def api_vendas_preco_aplicar():
    """Altera o preço dos anúncios marcados. Recalcula tudo na hora e nunca confia no que o navegador mostrou."""
    try:
        c = request.get_json(silent=True) or {}
        if c.get('conta') not in CONTAS_VENDAS:
            raise envios.ArquivoInvalido('Escolha a conta.')
        if c.get('confirmacao') != precos.CONFIRMACAO:
            raise envios.ArquivoInvalido('Confirmação obrigatória para alterar preço.')
        itens = c.get('itens')
        if not isinstance(itens, list) or not 1 <= len(itens) <= precos.MAX_APLICAR:
            raise envios.ArquivoInvalido('Envie de 1 a %d anúncios por vez.' % precos.MAX_APLICAR)
        params = _params_vendas(c)
        liberar = c.get('liberar_acima_limite') is True
        if c['conta'] == shopee.CONTA:
            return _preco_aplicar_shopee(itens, params, liberar)
        pedidos, vistos = [], set()
        for x in itens:
            if not isinstance(x, dict):
                raise envios.ArquivoInvalido('Item inválido.')
            mlb = str(x.get('mlb') or '').strip().upper()
            custo, meta = _decimal_ou_none(x.get('custo')), _decimal_ou_none(x.get('meta'))
            visto_atual, visto_novo = _decimal_ou_none(x.get('preco_atual_visto')), _decimal_ou_none(x.get('preco_novo_visto'))
            if not fontes._MLB.match(mlb) or mlb in vistos or None in (custo, meta, visto_atual, visto_novo) or visto_atual <= 0 or visto_novo <= 0:
                raise envios.ArquivoInvalido('Item inválido ou repetido.')
            vistos.add(mlb)
            pedidos.append((mlb, custo, meta, visto_atual, visto_novo, _imposto_item(x, params)))
        conta = c['conta']
        tk = fontes.token(conta)
        vendedor = fontes._vendedor(conta, tk)
        resultados = []
        for mlb, custo, meta, visto_atual, visto_novo, imposto in pedidos:
            r = {'mlb': mlb, 'status': 'PULADO', 'mensagem': ''}
            try:
                item = precos.buscar_item(tk, mlb)
                a = precos.analisar(tk, vendedor, item, custo, meta, imposto)
                if a['acao'] != 'subir':
                    raise precos.Bloqueio('Não precisa mais de ajuste: ' + a['mensagem'])
                atual, novo = precos.D(str(a['preco_atual'])), precos.D(str(a['preco_novo']))
                if abs(atual - visto_atual) > precos.D('0.009'):
                    raise precos.Bloqueio('O preço mudou no Mercado Livre desde que você viu. Calcule de novo.')
                if abs(novo / visto_novo - 1) * 100 > precos.DIVERGENCIA_MAX_PCT:
                    raise precos.Bloqueio('Custo, tarifa ou frete mudaram desde que você viu. Calcule de novo.')
                if a['requer_liberacao'] and not liberar:
                    raise precos.Bloqueio('Aumento acima de %s%% exige a liberação extra.' % precos.LIMITE_VARIACAO_PCT)
                if not precos.reservar(conta, mlb):
                    raise precos.Bloqueio('Este anúncio acabou de ser alterado. Aguarde um minuto.')
                ok, lido = precos.enviar_preco(tk, item, novo)
                r.update(status='OK' if ok else 'PENDENTE', preco_anterior=a['preco_atual'], preco_novo=a['preco_novo'], verificado=lido,
                         mensagem='Preço alterado e confirmado no Mercado Livre.' if ok else 'Enviado, mas o Mercado Livre ainda não confirmou. Confira no anúncio.')
                espelho.esquecer_preco(conta, mlb)
                log.info('PREÇO %s %s: %s -> %s (lido %s) %s', conta, mlb, atual, novo, lido, r['status'])
            except precos.Bloqueio as exc:
                r['mensagem'] = str(exc)
            except Exception as exc:
                log.exception('Falha ao alterar o preço de %s', mlb)
                r.update(status='ERRO', mensagem=str(exc)[:200])
            resultados.append(r)
        return jsonify(ok=True, conta=conta, somente_leitura=False, resultados=resultados, atualizados=sum(r['status'] == 'OK' for r in resultados))
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/skus/exportar')
def api_skus_exportar():
    """Baixa em Excel a lista que está na tela (anúncios encontrados, em geral os sem SKU). Somente leitura: não altera nada no Mercado Livre."""
    try:
        c = request.get_json(silent=True) or {}
        bruto = c.get('itens')
        if not isinstance(bruto, list) or not 1 <= len(bruto) <= 20000:
            raise envios.ArquivoInvalido('Não há anúncios na lista para baixar.')
        linhas = []
        for r in bruto:
            if not isinstance(r, dict) or r.get('conta') not in fontes.CONTAS or not fontes._MLB.match(str(r.get('mlb') or '')):
                raise envios.ArquivoInvalido('Dados inválidos na lista.')
            t = lambda k, n=300: _seguro(str(r.get(k) or '')[:n])
            var = r.get('variacao')
            linhas.append([t('conta'), t('mlb'), t('titulo', 200), '' if var is None else _seguro(str(var)[:30]), t('variacao_nome', 120), t('status', 30), t('sku_atual', 100) or '(sem SKU)',
                           t('sku_novo', 100), t('link', 200)])
        busca = _seguro(str(c.get('busca') or '')[:120])
        buf = _gerar_xlsx_vendas('Anúncios', ['Conta', 'MLB', 'Título do anúncio', 'Variação (ID)', 'Nome da variação', 'Status', 'SKU atual', 'SKU novo (digitado)', 'Link'], linhas,
                                 [8, 16, 70, 14, 30, 12, 22, 22, 45], (), [['Busca', busca], ['Gerado em', datetime.now(FUSO).strftime('%d/%m/%Y %H:%M')],
                                 ['Anúncios na lista', len(linhas)], ['Observação', 'Lista só para consulta. Para preencher o SKU use a aba Trocar SKU.']])
        return send_file(buf, mimetype=XLSX, as_attachment=True, download_name='anuncios_sem_sku_%s.xlsx' % datetime.now(FUSO).strftime('%Y-%m-%d_%H%M'))
    except Exception as exc:
        return _erro(exc)


@app.post('/api/skus/buscar')
def api_skus_buscar():
    """Um passo da varredura dos anúncios da conta. Somente leitura: mostra o que mudaria, não altera nada."""
    try:
        c = request.get_json(silent=True) or {}
        if c.get('conta') not in fontes.CONTAS:
            raise envios.ArquivoInvalido('Escolha a conta do Mercado Livre.')
        try:
            regra = skus.validar_regra(c.get('modo'), c.get('termo'), c.get('novo'), c.get('escopo'), c.get('como'))
        except skus.Bloqueio as exc:
            raise envios.ArquivoInvalido(str(exc))
        d = skus.varrer(c['conta'], regra, c.get('scroll_id'))
        return jsonify(ok=True, somente_leitura=True, conta=c['conta'], **d)
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/skus/diagnostico')
def api_skus_diagnostico():
    """Somente leitura: mostra os SKUs e as fotos que o Mercado Livre guarda de um anúncio (para entender recusas)."""
    try:
        c = request.get_json(silent=True) or {}
        mlb = str(c.get('mlb') or '').strip().upper()
        if c.get('conta') not in fontes.CONTAS or not fontes._MLB.match(mlb):
            raise envios.ArquivoInvalido('Informe a conta e o código do anúncio (MLB...).')
        try:
            d = skus.diagnosticar(c['conta'], mlb)
        except skus.Bloqueio as exc:
            raise envios.ArquivoInvalido(str(exc))
        return jsonify(ok=True, somente_leitura=True, **d)
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/skus/aplicar')
def api_skus_aplicar():
    """Troca o SKU dos anúncios marcados. Lê cada anúncio de novo, só troca se o SKU ainda for o que a pessoa viu e confere depois."""
    try:
        c = request.get_json(silent=True) or {}
        if c.get('conta') not in fontes.CONTAS:
            raise envios.ArquivoInvalido('Escolha a conta do Mercado Livre.')
        if c.get('confirmacao') != skus.CONFIRMACAO:
            raise envios.ArquivoInvalido('Confirmação obrigatória para trocar SKU.')
        try:
            regra = skus.validar_regra(c.get('modo'), c.get('termo'), c.get('novo'), c.get('escopo'))
        except skus.Bloqueio as exc:
            raise envios.ArquivoInvalido(str(exc))
        if regra[0] in skus.MODOS_STATUS:
            raise envios.ArquivoInvalido('Esta busca serve só para pausar ou reativar anúncios.')
        itens = c.get('itens')
        if not isinstance(itens, list) or not 1 <= len(itens) <= skus.MAX_APLICAR * 20:
            raise envios.ArquivoInvalido('Envie de 1 a %d locais por vez.' % (skus.MAX_APLICAR * 20))
        grupos = {}
        for x in itens:
            if not isinstance(x, dict):
                raise envios.ArquivoInvalido('Item inválido.')
            mlb = str(x.get('mlb') or '').strip().upper()
            var = x.get('variacao')
            visto = str(x.get('sku_visto') or '').strip()
            if not fontes._MLB.match(mlb) or (not visto and regra[0] not in skus.MODOS_INDIVIDUAL) or not (var is None or (isinstance(var, int) and not isinstance(var, bool))):
                raise envios.ArquivoInvalido('Item inválido.')
            individual = str(x.get('sku_novo') or '').strip()
            sku_linha = individual or regra[2]
            if skus.sku_por_linha(regra) and (not sku_linha or len(sku_linha) > skus.MAX_SKU or skus._CTRL.search(sku_linha)):
                raise envios.ArquivoInvalido('Digite um SKU válido (até %d caracteres) em cada anúncio marcado.' % skus.MAX_SKU)
            alvos = grupos.setdefault(mlb, [])
            if any(a[0] == var for a in alvos):
                raise envios.ArquivoInvalido('Item repetido.')
            alvos.append((var, visto, individual))
        if len(grupos) > skus.MAX_APLICAR:
            raise envios.ArquivoInvalido('Envie no máximo %d anúncios por vez.' % skus.MAX_APLICAR)
        conta = c['conta']
        tk = fontes.token(conta)
        vendedor = fontes._vendedor(conta, tk)
        resultados = []
        def um(par):
            mlb, alvos = par
            r = skus.trocar_item(conta, tk, vendedor, mlb, alvos, regra)
            log.info('SKU %s %s: %s %s', conta, mlb, r['status'], r['trocas'])
            return r
        with ThreadPoolExecutor(max_workers=len(grupos)) as ex:      # os anúncios do pedido são trocados ao mesmo tempo (cada um relê, grava e confere)
            resultados = list(ex.map(um, grupos.items()))
        return jsonify(ok=True, conta=conta, somente_leitura=False, resultados=resultados, trocados=sum(r['status'] == 'OK' for r in resultados))
    except Exception as exc:
        return _erro_fonte(exc)


def _busca_acao(c, modo):
    """(como, termo) da busca que trouxe os anúncios (pausar/reativar pela tela Trocar SKU), ou None. O anúncio só muda se ainda casar com ela."""
    if not c.get('como'):
        return None
    try:
        r = skus.validar_regra(modo, c.get('termo'), '', '', c.get('como'))
    except skus.Bloqueio as exc:
        raise envios.ArquivoInvalido(str(exc))
    return r[2], r[1]


def _itens_acao(c, extra=None, shopee_ok=False):
    """Valida conta + lista de anúncios [{mlb, ...}] (sem repetir) de uma ação manual. Na Shopee, `mlb` é o item_id."""
    if shopee_ok and c.get('conta') == shopee.CONTA:
        itens = c.get('itens')
        if not isinstance(itens, list) or not 1 <= len(itens) <= 10:
            raise envios.ArquivoInvalido('Envie de 1 a 10 anúncios por vez.')
        vistos, saida = set(), []
        for x in itens:
            try:
                item_id = shopee.validar_item_id((x or {}).get('mlb') if isinstance(x, dict) else None)
            except shopee.Bloqueio as exc:
                raise envios.ArquivoInvalido(str(exc))
            if item_id in vistos:
                raise envios.ArquivoInvalido('Anúncio repetido.')
            vistos.add(item_id)
            saida.append((item_id, x))
        return saida
    if c.get('conta') not in fontes.CONTAS:
        raise envios.ArquivoInvalido('Escolha a conta do Mercado Livre.')
    itens = c.get('itens')
    if not isinstance(itens, list) or not 1 <= len(itens) <= 10:
        raise envios.ArquivoInvalido('Envie de 1 a 10 anúncios por vez.')
    vistos, saida = set(), []
    for x in itens:
        mlb = str(x.get('mlb') or '').strip().upper() if isinstance(x, dict) else ''
        if not fontes._MLB.match(mlb) or mlb in vistos:
            raise envios.ArquivoInvalido('Anúncio inválido ou repetido.')
        vistos.add(mlb)
        saida.append((mlb, x))
    return saida


@app.post('/api/vendas/pausar')
def api_vendas_pausar():
    """Pausa os anúncios marcados (só ativos). Relê cada um na hora e confere depois."""
    try:
        c = request.get_json(silent=True) or {}
        if c.get('confirmacao') != anuncios.CONFIRMACAO_PAUSAR:
            raise envios.ArquivoInvalido('Confirmação obrigatória para pausar anúncios.')
        lista = _itens_acao(c, shopee_ok=True)
        if c['conta'] == shopee.CONTA:
            with ThreadPoolExecutor(max_workers=min(3, len(lista))) as ex:
                resultados = list(ex.map(lambda p: shopee.pausar_item(p[0]), lista))
            for r in resultados:
                log.info('PAUSAR SHOPEE %s: %s', r['mlb'], r['status'])
            return jsonify(ok=True, conta=shopee.CONTA, somente_leitura=False, resultados=resultados, pausados=sum(r['status'] == 'OK' for r in resultados))
        busca = _busca_acao(c, skus.MODO_PAUSAR)
        conta = c['conta']
        tk = fontes.token(conta)
        vendedor = fontes._vendedor(conta, tk)
        with ThreadPoolExecutor(max_workers=min(3, len(lista))) as ex:      # poucos de cada vez: o ML recusa (429) quando chegam muitos juntos
            resultados = list(ex.map(lambda p: anuncios.pausar_item(conta, tk, vendedor, p[0], str(p[1].get('sku_visto') or '').strip()[:skus.MAX_SKU], busca), lista))
        for r in resultados:
            log.info('PAUSAR %s %s: %s', conta, r['mlb'], r['status'])
        return jsonify(ok=True, conta=conta, somente_leitura=False, resultados=resultados, pausados=sum(r['status'] == 'OK' for r in resultados))
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/skus/reativar')
def api_skus_reativar():
    """Reativa os anúncios marcados (só pausados). Relê cada um na hora, só reativa se ainda tiver o SKU visto e confere depois."""
    try:
        c = request.get_json(silent=True) or {}
        if c.get('confirmacao') != anuncios.CONFIRMACAO_REATIVAR:
            raise envios.ArquivoInvalido('Confirmação obrigatória para reativar anúncios.')
        lista = _itens_acao(c)
        busca = _busca_acao(c, skus.MODO_REATIVAR)
        conta = c['conta']
        tk = fontes.token(conta)
        vendedor = fontes._vendedor(conta, tk)
        with ThreadPoolExecutor(max_workers=min(3, len(lista))) as ex:      # poucos de cada vez: o ML recusa (429) quando chegam muitos juntos
            resultados = list(ex.map(lambda p: anuncios.reativar_item(conta, tk, vendedor, p[0], str(p[1].get('sku_visto') or '').strip()[:skus.MAX_SKU], busca), lista))
        for r in resultados:
            log.info('REATIVAR %s %s: %s', conta, r['mlb'], r['status'])
        return jsonify(ok=True, conta=conta, somente_leitura=False, resultados=resultados, reativados=sum(r['status'] == 'OK' for r in resultados))
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/skus/pausas-registrar')
def api_skus_pausas_registrar():
    """Anota na aba 'Pausas por SKU' da planilha quantos anúncios do SKU foram pausados/reativados e quantos deram erro. Escreve só na planilha."""
    try:
        c = request.get_json(silent=True) or {}
        tipo = c.get('tipo')
        if tipo not in ('pausa', 'reativacao'):
            raise envios.ArquivoInvalido('Tipo de registro inválido.')
        sku = str(c.get('sku') or '').strip()
        if not sku or len(sku) > skus.MAX_SKU or skus._CTRL.search(sku):
            raise envios.ArquivoInvalido('SKU inválido.')
        def inteiro(v):
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 100000:
                raise envios.ArquivoInvalido('Quantidade inválida.')
            return v
        ok, erros = inteiro(c.get('ok')), inteiro(c.get('erros'))
        if not ok and not erros:
            raise envios.ArquivoInvalido('Nada para anotar: nenhum anúncio foi alterado nem deu erro.')
        contas = c.get('contas')
        if not isinstance(contas, list) or not contas or any(x not in fontes.CONTAS for x in contas):
            raise envios.ArquivoInvalido('Conta inválida.')
        reg = {'tipo': tipo, 'sku': sku, 'ok': ok, 'erros': erros, 'contas': sorted(set(contas)), 'motivo': '', 'previsao': ''}
        if tipo == 'pausa':
            motivo = c.get('motivo')
            if motivo not in fontes.MOTIVOS_PAUSA:
                raise envios.ArquivoInvalido('Escolha o motivo da pausa: falta de estoque ou produto descontinuado.')
            reg['motivo'] = motivo
            if motivo == 'FALTA_ESTOQUE':
                try:
                    reg['previsao'] = datetime.strptime(str(c.get('previsao') or ''), '%Y-%m-%d').strftime('%Y-%m-%d')
                except ValueError:
                    raise envios.ArquivoInvalido('Informe a data prevista para o SKU chegar (é nela que ele será reativado).')
        return jsonify(ok=True, **fontes.pausas_registrar(reg))
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/skus/pausas-upseller')
def api_skus_pausas_upseller():
    """SKUs pausados pelo UpSeller (fora do site): só anota na aba 'Pausas por SKU' (motivo e previsão). Não mexe no Mercado Livre nem na Shopee."""
    try:
        c = request.get_json(silent=True) or {}
        lista = c.get('skus')
        if not isinstance(lista, list):
            raise envios.ArquivoInvalido('Informe os SKUs, um por linha.')
        saida, vistos = [], set()
        for x in lista:
            sku = str(x or '').strip() if isinstance(x, (str, int)) and not isinstance(x, bool) else None
            if sku is None or len(sku) > skus.MAX_SKU or skus._CTRL.search(sku):
                raise envios.ArquivoInvalido('SKU inválido: ' + str(x)[:40])
            if sku and sku.upper() not in vistos:
                vistos.add(sku.upper()); saida.append(sku)
        if not saida:
            raise envios.ArquivoInvalido('Informe pelo menos um SKU (um por linha).')
        if len(saida) > fontes.MAX_PAUSAS_UPSELLER:
            raise envios.ArquivoInvalido('No máximo %d SKUs de uma vez.' % fontes.MAX_PAUSAS_UPSELLER)
        motivo = c.get('motivo')
        if motivo not in fontes.MOTIVOS_PAUSA:
            raise envios.ArquivoInvalido('Escolha o motivo da pausa: falta de estoque ou produto descontinuado.')
        previsao = ''
        if motivo == 'FALTA_ESTOQUE':
            try:
                previsao = datetime.strptime(str(c.get('previsao') or ''), '%Y-%m-%d').strftime('%Y-%m-%d')
            except ValueError:
                raise envios.ArquivoInvalido('Informe a data prevista para o SKU chegar (é nela que ele será reativado).')
        contas = c.get('contas') or []
        if not isinstance(contas, list) or any(x not in ('ML19', 'ML44', 'SHOPEE') for x in contas):
            raise envios.ArquivoInvalido('Loja inválida.')
        r = fontes.pausas_upseller(saida, motivo, previsao, sorted(set(contas)))
        log.info('PAUSAS UPSELLER anotadas: %d SKU(s), motivo %s', len(saida), motivo)
        return jsonify(ok=True, somente_leitura=False, skus=saida, **r)
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/skus/pausas-ler')
def api_skus_pausas_ler():
    """Lê da aba 'Pausas por SKU' os SKUs que continuam pausados (com motivo e previsão de chegada). Somente leitura."""
    try:
        return jsonify(ok=True, somente_leitura=True, pausas=fontes.pausas_ler())
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/vendas/anuncios-skus')
def api_vendas_anuncios_skus():
    """Somente leitura: SKU de cada variação dos anúncios marcados (para a pessoa digitar o SKU novo de cada uma)."""
    try:
        c = request.get_json(silent=True) or {}
        lista = _itens_acao(c, shopee_ok=True)
        conta = c['conta']
        if conta == shopee.CONTA:
            def um_shopee(p):
                try:
                    return shopee.skus_do_anuncio(p[0])
                except shopee.Bloqueio as exc:
                    return {'mlb': p[0], 'erro': str(exc), 'locais': []}
                except fontes.FonteIndisponivel as exc:
                    return {'mlb': p[0], 'erro': 'Falha ao falar com a Shopee: ' + str(exc)[:120], 'locais': []}
            with ThreadPoolExecutor(max_workers=len(lista)) as ex:
                return jsonify(ok=True, somente_leitura=True, conta=conta, anuncios=list(ex.map(um_shopee, lista)))
        tk = fontes.token(conta)
        vendedor = fontes._vendedor(conta, tk)

        def um(p):
            try:
                return anuncios.skus_do_anuncio(tk, vendedor, p[0])
            except anuncios.Bloqueio as exc:
                return {'mlb': p[0], 'erro': str(exc), 'locais': []}
            except (RuntimeError, ValueError) as exc:
                return {'mlb': p[0], 'erro': 'Falha ao falar com o Mercado Livre: ' + str(exc)[:120], 'locais': []}
        with ThreadPoolExecutor(max_workers=len(lista)) as ex:
            anuncios_ = list(ex.map(um, lista))
        return jsonify(ok=True, somente_leitura=True, conta=conta, anuncios=anuncios_)
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/vendas/sku-trocar')
def api_vendas_sku_trocar():
    """Troca o SKU de anúncios marcados na lista de vendas (um SKU novo por anúncio)."""
    try:
        c = request.get_json(silent=True) or {}
        if c.get('confirmacao') != skus.CONFIRMACAO:
            raise envios.ArquivoInvalido('Confirmação obrigatória para trocar SKU.')
        lista = _itens_acao(c, shopee_ok=True)
        conta = c['conta']
        if conta == shopee.CONTA:
            with ThreadPoolExecutor(max_workers=len(lista)) as ex:
                resultados = list(ex.map(lambda p: shopee.trocar_sku_item(p[0], p[1].get('trocas')), lista))
            for r in resultados:
                log.info('SKU (vendas) SHOPEE %s: %s %s', r['mlb'], r['status'], r.get('trocas'))
            return jsonify(ok=True, conta=conta, somente_leitura=False, resultados=resultados, trocados=sum(r['status'] == 'OK' for r in resultados))
        tk = fontes.token(conta)
        vendedor = fontes._vendedor(conta, tk)
        with ThreadPoolExecutor(max_workers=len(lista)) as ex:
            resultados = list(ex.map(lambda p: anuncios.trocar_sku_item(conta, tk, vendedor, p[0], p[1].get('trocas') if 'trocas' in p[1] else [{'sku_atual': p[1].get('sku_atual'), 'sku_novo': p[1].get('sku_novo')}]), lista))
        for r in resultados:
            log.info('SKU (vendas) %s %s: %s %s', conta, r['mlb'], r['status'], r.get('trocas'))
        return jsonify(ok=True, conta=conta, somente_leitura=False, resultados=resultados, trocados=sum(r['status'] == 'OK' for r in resultados))
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/vendas/exportar-manual')
def api_vendas_exportar_manual():
    """Lista do que não foi calculado ou atualizado, para a pessoa mexer na mão no Mercado Livre."""
    try:
        c = request.get_json(silent=True) or {}
        bruto = c.get('itens')
        if not isinstance(bruto, list) or not 1 <= len(bruto) <= 5000:
            raise envios.ArquivoInvalido('Nada para exportar.')
        linhas = []
        for r in bruto:
            if not isinstance(r, dict):
                raise envios.ArquivoInvalido('Dados inválidos.')
            t = lambda k: _seguro(str(r.get(k) or '')[:300])
            linhas.append([t('tipo'), t('conta'), t('mlb'), t('sku'), t('produto'), t('situacao'), _num(r.get('preco_atual')), _num(r.get('preco_necessario')), t('motivo')])
        buf = _gerar_xlsx_vendas('Fazer na mão', ['O que houve', 'Conta', 'MLB', 'SKU', 'Produto', 'Situação', 'Preço atual (R$)', 'Preço necessário (R$)', 'Motivo / o que fazer'], linhas,
                                 [20, 7, 15, 22, 50, 18, 14, 16, 80], (7, 8), [['Período', str(c.get('periodo') or '')[:60]], ['Gerado em', datetime.now(FUSO).strftime('%d/%m/%Y %H:%M')],
                                 ['Observação', 'Itens que o painel não calculou ou não conseguiu atualizar. Altere o preço direto no Mercado Livre.']])
        return send_file(buf, mimetype=XLSX, as_attachment=True, download_name='fazer_na_mao_%s.xlsx' % datetime.now(FUSO).strftime('%Y-%m-%d_%H%M'))
    except Exception as exc:
        return _erro(exc)


# ------------------------------------------------------------------ Vendas divididas em pacotes (aviso ao comprador)
def _por_conta(lista):
    por = {}
    for v in lista:
        por.setdefault(v['conta'], []).append(v['pack'])
    return por


@app.post('/api/vendas/divididas-estado')
def api_vendas_divididas_estado():
    """SOMENTE LEITURA: para cada venda dividida, se o aviso já foi enviado e se o ML deixa enviar."""
    try:
        lista = divididas.validar(request.get_json(silent=True) or {})
        saida = []
        for conta, packs in _por_conta(lista).items():
            tk = fontes.token(conta)
            vendedor = fontes._vendedor(conta, tk)
            with ThreadPoolExecutor(max_workers=min(4, len(packs))) as ex:
                saida += list(ex.map(lambda p: divididas.estado(conta, tk, vendedor, p), packs))
        return jsonify(ok=True, somente_leitura=True, estados=saida)
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/vendas/divididas-avisar')
def api_vendas_divididas_avisar():
    """Manda ao comprador o aviso de que a venda veio em N pacotes. Exige confirmação; uma vez por venda (confere na conversa)."""
    try:
        c = request.get_json(silent=True) or {}
        if c.get('confirmacao') != divididas.CONFIRMACAO:
            raise envios.ArquivoInvalido('Confirmação obrigatória para enviar o aviso ao comprador.')
        if c.get('automatico') is True and not _aviso_auto():
            raise envios.ArquivoInvalido('O envio automático do aviso está desligado (EXP_AVISO_PACOTES_AUTO no Render). Envie pela caixa, com confirmação.')
        lista = divididas.validar(c)
        resultados = []
        for conta, packs in _por_conta(lista).items():
            tk = fontes.token(conta)
            vendedor = fontes._vendedor(conta, tk)
            for p in packs:                                   # um por vez: o ML trava mensagens simultâneas da mesma conta (409)
                r = divididas.avisar(conta, tk, vendedor, p)
                log.info('AVISO PACOTES %s %s: %s %s', conta, p, r['status'], 'auto' if c.get('automatico') is True else 'manual')
                resultados.append(r)
        return jsonify(ok=True, somente_leitura=False, resultados=resultados, enviados=sum(r['status'] == 'OK' for r in resultados))
    except Exception as exc:
        return _erro_fonte(exc)


@app.post('/api/vendas/raio-x')
def api_vendas_raio_x():
    """SOMENTE LEITURA: mostra como o ML guarda um pedido/envio (sem dados pessoais), para investigar vendas divididas."""
    try:
        c = request.get_json(silent=True) or {}
        conta, pedido, envio = c.get('conta'), str(c.get('pedido') or '').strip(), str(c.get('envio') or '').strip()
        if conta not in fontes.CONTAS:
            raise envios.ArquivoInvalido('Escolha a conta do Mercado Livre (ML19 ou ML44).')
        if (pedido and not (pedido.isdigit() and len(pedido) <= 20)) or (envio and not (envio.isdigit() and len(envio) <= 20)) or not (pedido or envio):
            raise envios.ArquivoInvalido('Informe o número do pedido e/ou do envio (só números).')
        return jsonify(ok=True, somente_leitura=True, **fontes.raio_x(conta, pedido, envio))
    except Exception as exc:
        return _erro_fonte(exc)


# ---------------------------------------------------------------- Expedição ML: etiqueta e bipe (registro no banco de dados)
def _erro_expedicao(exc):
    if isinstance(exc, banco.BancoIndisponivel):
        return jsonify(ok=False, error=str(exc)), 503
    if isinstance(exc, (expedicao.NaoConferido, expedicao.PedidoInvalido)):
        return jsonify(ok=False, error=str(exc)), 400
    if type(exc) is RuntimeError:                           # fontes._ml: o Mercado Livre não respondeu
        return jsonify(ok=False, error='O Mercado Livre não respondeu agora (%s). Tente de novo em instantes.' % str(exc)[:80]), 503
    return _erro_fonte(exc)


def _nome_pessoa(c, campo='quem', obrigatorio=True):
    nome = ' '.join(str(c.get(campo) or '').split())[:80]
    if obrigatorio and len(nome) < MIN_AUTORIZA_NOME:
        raise envios.ArquivoInvalido('Escreva o seu nome no alto da tela (2 letras ou mais): ele fica no registro.')
    return nome


@app.get('/expedicao')
def expedicao_pagina():
    return render_template('expedicao.html', abas=ABAS, ativa='expedicao', banco_ligado=banco.configurado(), max_imprimir=expedicao.MAX_IMPRIMIR,
                           max_conferir=expedicao.MAX_CONFERIR, hoje=datetime.now(FUSO).strftime('%Y-%m-%d'))


@app.get('/bipar')
def bipar_pagina():
    return render_template('bipar.html', abas=ABAS, ativa='bipar', banco_ligado=banco.configurado())


@app.post('/api/expedicao/estado')
def api_expedicao_estado():
    """SOMENTE LEITURA (banco): etapa de cada envio da lista e tudo que está impresso/embalado e ainda não saiu."""
    try:
        lista = (request.get_json(silent=True) or {}).get('envios')
        if not isinstance(lista, list) or len(lista) > 3000 or any(not re.match(r'^\d{8,15}$', str(e)) for e in lista):
            raise envios.ArquivoInvalido('Lista de envios inválida.')
        estados = {}
        for i in range(0, len(lista), 500):
            estados.update(registro.ler(lista[i:i + 500]))
        return jsonify(ok=True, estados=estados, abertas=registro.abertas())
    except Exception as exc:
        return _erro_expedicao(exc)


@app.post('/api/expedicao/imprimir')
def api_expedicao_imprimir():
    """Etiquetas do ML (uma conta por vez). O arquivo vai em base64 junto com o resultado de cada venda."""
    try:
        c = request.get_json(silent=True) or {}
        quem, pares = _nome_pessoa(c), expedicao.validar_envios(c.get('envios'), expedicao.MAX_IMPRIMIR)
        formato = c.get('formato')
        if formato not in ('pdf', 'zpl') or len({p['conta'] for p in pares}) != 1:
            raise envios.ArquivoInvalido('Escolha PDF ou Zebra e imprima uma loja por vez.')
        autoriza, motivo = _nome_pessoa(c, 'autorizado_por', False), ' '.join(str(c.get('motivo') or '').split())[:300]
        if (autoriza or motivo) and (len(autoriza) < MIN_AUTORIZA_NOME or len(motivo) < MIN_AUTORIZA_MOTIVO):
            raise envios.ArquivoInvalido('Para imprimir de novo, escreva quem autoriza (2 letras ou mais) e o motivo (3 letras ou mais).')
        r = expedicao.imprimir(pares, formato, quem, autoriza, motivo)
        nome = 'etiquetas_%s%s_%s.%s' % (pares[0]['conta'], '_reimpressao' if autoriza else '', datetime.now(FUSO).strftime('%d-%m-%Y_%H-%M-%S'), formato)
        planilha = expedicao.anotar_na_planilha(r['impressas'], nome, autoriza, motivo) if r['arquivo'] else True
        log.info('ETIQUETAS ML %s: %d no arquivo de %d pedidas', pares[0]['conta'], len(r.get('impressas') or []), len(pares))
        return jsonify(ok=True, resultados=r['resultados'], nome=nome, formato=formato, planilha_ok=planilha, arquivo=base64.b64encode(r['arquivo']).decode() if r['arquivo'] else None)
    except Exception as exc:
        return _erro_expedicao(exc)


@app.post('/api/expedicao/conferir')
def api_expedicao_conferir():
    """Relê no ML as que já têm etiqueta: descobre canceladas e as que já saíram (só grava no nosso banco)."""
    try:
        return jsonify(ok=True, resultados=expedicao.conferir(expedicao.validar_envios((request.get_json(silent=True) or {}).get('envios'), expedicao.MAX_CONFERIR)))
    except Exception as exc:
        return _erro_expedicao(exc)


@app.post('/api/expedicao/bipar')
def api_expedicao_bipar():
    try:
        c = request.get_json(silent=True) or {}
        if c.get('modo') not in ('embalar', 'coleta', 'consultar'):
            raise envios.ArquivoInvalido('Escolha o que o bipe faz.')
        return jsonify(ok=True, **expedicao.bipar(c.get('codigo'), c['modo'], _nome_pessoa(c, obrigatorio=c['modo'] != 'consultar')))
    except Exception as exc:
        return _erro_expedicao(exc)


@app.post('/api/expedicao/separadas')
def api_expedicao_separadas():
    """A pessoa confirma que tirou da bancada os pacotes cancelados (só o nosso registro)."""
    try:
        c = request.get_json(silent=True) or {}
        return jsonify(ok=True, separadas=registro.separar_canceladas([p['envio'] for p in expedicao.validar_envios(c.get('envios'), 200)], _nome_pessoa(c)))
    except Exception as exc:
        return _erro_expedicao(exc)


@app.post('/api/expedicao/desfazer-bipe')
def api_expedicao_desfazer_bipe():
    try:
        c = request.get_json(silent=True) or {}
        envio, motivo = str(c.get('envio') or ''), ' '.join(str(c.get('motivo') or '').split())[:300]
        if not re.match(r'^\d{8,15}$', envio) or len(motivo) < MIN_AUTORIZA_MOTIVO:
            raise envios.ArquivoInvalido('Escreva o motivo (3 letras ou mais) para desfazer o bipe.')
        return jsonify(ok=True, feito=registro.desfazer_embalagem(envio, _nome_pessoa(c), motivo))
    except Exception as exc:
        return _erro_expedicao(exc)


CAB_HIST = ['Data e hora', 'O que aconteceu', 'Loja', 'Venda', 'Nº do envio', 'Quem', 'Autorizado por', 'Motivo', 'Detalhe']
ACAO_ROTULO = {'IMPRESSA': 'Etiqueta impressa', 'REIMPRESSA': 'Etiqueta impressa de novo (autorizada)', 'IMPRESSAO_NAO_SAIU': 'Etiqueta não saiu', 'EMBALADA': 'Embalada', 'COLETADA': 'Entregue na coleta',
               'CANCELADA': 'Venda cancelada', 'CANCELADA_SEPARADA': 'Pacote cancelado separado', 'BIPE_DESFEITO': 'Bipe desfeito'}


@app.post('/api/expedicao/historico')
def api_expedicao_historico():
    """SOMENTE LEITURA: Excel com tudo que foi registrado no período."""
    try:
        c = request.get_json(silent=True) or {}
        de, ate = _data(c.get('de')), _data(c.get('ate'))
        if ate < de or (ate - de).days > 31:
            raise envios.ArquivoInvalido('Período inválido (máximo de 31 dias).')
        linhas = [[h['em'], ACAO_ROTULO.get(h['acao'], h['acao']), h['conta'], h['venda'], h['envio'], _seguro(h['quem']), _seguro(h['autorizado_por']), _seguro(h['motivo']), _seguro(h['detalhe'])]
                  for h in registro.historico(de.strftime('%Y-%m-%d'), ate.strftime('%Y-%m-%d'))]
        buf = _gerar_xlsx_vendas('Registro', CAB_HIST, linhas, [20, 34, 8, 20, 16, 18, 18, 36, 28], [], [['Período', '%s a %s' % (de.strftime('%d/%m/%Y'), ate.strftime('%d/%m/%Y'))], ['Registros', len(linhas)]])
        return send_file(buf, mimetype=XLSX, as_attachment=True, download_name='registro_expedicao_%s_a_%s.xlsx' % (de.strftime('%d-%m-%Y'), ate.strftime('%d-%m-%Y')))
    except Exception as exc:
        return _erro_expedicao(exc)
