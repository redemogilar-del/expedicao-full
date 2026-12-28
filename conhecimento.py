"""Conhecimento por SKU vindo da planilha do dono (Prompt Geral, Regras Gerais, Respostas Padrão, Informações por SKU e Base de Conhecimento
da família). Só LEITURA: o site nunca altera essa planilha; quem edita é você, lá. Sem Flask.

Apps Script da planilha (ação conhecimento_sku; trecho em apps_script/conhecimento_sku.gs). Variáveis: EXP_CONHECIMENTO_URL e EXP_CONHECIMENTO_KEY.
Se esse caminho falhar (ex.: "Chave inválida"), lê a mesma planilha pelo Apps Script do ML Hub (ação ia_conhecimento_sku).
Ordem de prioridade para a IA (a mesma da planilha): Regras Especiais do SKU > Base de Conhecimento da família > anúncio.
"""
import os
import threading
import time

import requests

import aprendizado
import envios
import fontes

MAX_SKUS = 10
LIM = {'prompt': 4000, 'regra': 400, 'resposta': 600, 'especiais': 3000, 'topico': 80, 'base': 1500}
MAX_REGRAS, MAX_RESPOSTAS, MAX_TOPICOS = 60, 30, 20
MAX_ESPECIAIS_TOTAL, MAX_BASE_TOTAL = 6000, 6000       # acima disto vai para a IA só o que tem ligação com a pergunta
TTL = 600                                              # a planilha é grande e demora: a IA reaproveita a leitura por 10 min
_CACHE, _LOCK = {}, threading.Lock()


def _direto():
    """(url, senha) do Apps Script da própria planilha de conhecimento, ou None."""
    url, chave = os.environ.get('EXP_CONHECIMENTO_URL', '').strip(), os.environ.get('EXP_CONHECIMENTO_KEY', '').strip()
    return (url, chave) if url.startswith('https://script.google.com/') and chave else None


def configurado():
    return bool(_direto()) or bool(os.environ.get('EXP_SHEETS_URL', '').strip() and os.environ.get('EXP_SHEETS_KEY', '').strip())


def _pelo_direto(dados):
    if not _direto():
        raise fontes.FonteIndisponivel('A planilha de conhecimento ainda não está ligada (falta EXP_CONHECIMENTO_URL e EXP_CONHECIMENTO_KEY no Render).')
    url, chave = _direto()
    try:
        d = fontes._post_planilha(url, dict(dados, chave=chave, acao='conhecimento_sku'), 35, tentativas=2)       # só leitura: pode repetir
    except (requests.RequestException, ValueError) as exc:
        raise fontes.FonteIndisponivel('Não consegui falar com a planilha de conhecimento agora (%s). Tente de novo.' % str(exc)[:60])
    if not isinstance(d, dict) or d.get('ok') is not True:
        msg = str(d.get('error') or '')[:120] if isinstance(d, dict) else ''
        raise fontes.FonteIndisponivel('A planilha de conhecimento não aceitou o pedido%s. Confira se o trecho de apps_script/conhecimento_sku.gs foi colado, publicado numa nova versão, e se a chave é a mesma do Render.' % (' (' + msg + ')' if msg else ''))
    return d


def _pelo_ml_hub(dados):
    """Mesma leitura pelo Apps Script do ML Hub (apps_script/ia_aprendizado.gs), que já tem a senha certa no Render."""
    return fontes._sheets_post(dict(dados, acao='ia_conhecimento_sku'), tentativas=2, falta='A leitura das regras pelo Apps Script do ML Hub ainda não foi ligada.')


def _chamar(**dados):
    """Dois caminhos para a mesma planilha; o que funcionou por último é tentado primeiro. Os dois falhando, a mensagem traz os dois motivos."""
    caminhos = [_pelo_direto, _pelo_ml_hub]
    if _CACHE.get('ml_hub'):
        caminhos.reverse()
    erros = []
    for f in caminhos:
        try:
            d = f(dados)
            _CACHE['ml_hub'] = f is _pelo_ml_hub
            return d
        except fontes.FonteIndisponivel as exc:
            erros.append((f, str(exc)))
    direto = dict(erros)[_pelo_direto]
    reserva = dict(erros)[_pelo_ml_hub]
    # Os dois falharam: mostra os dois motivos (antes só o do caminho direto aparecia e o da reserva se perdia).
    raise fontes.FonteIndisponivel('%s | Caminho reserva (Apps Script do ML Hub): %s' % (direto, reserva))


def _txt(v, limite):
    return str(v or '').replace('\r\n', '\n').strip()[:limite]


def _lista(v, limite, maximo):
    return [t for t in (_txt(x, limite) for x in (v if isinstance(v, list) else [])) if t][:maximo]


def _limpar_skus(skus):
    if not isinstance(skus, list):
        raise envios.ArquivoInvalido('Lista de SKUs inválida.')
    saida = []
    for s in skus:
        s = str(s or '').strip()
        if s and len(s) <= 80 and s not in saida:
            saida.append(s)
    if len(saida) > MAX_SKUS:
        raise envios.ArquivoInvalido('SKUs demais de uma vez (máximo %d).' % MAX_SKUS)
    return saida


def ler(skus):
    """{'geral': {prompt, regras, respostas}, 'skus': {sku pedido: {encontrado, familia, regras_especiais, base_encontrada, base}}}.
    Falha vira FonteIndisponivel: nunca vira 'sem dados'."""
    lista = _limpar_skus(skus)
    d = _chamar(skus=lista)
    g = d.get('geral') if isinstance(d.get('geral'), dict) else {}
    geral = {'prompt': _txt(g.get('prompt'), LIM['prompt']), 'regras': _lista(g.get('regras'), LIM['regra'], MAX_REGRAS),
             'respostas': _lista(g.get('respostas'), LIM['resposta'], MAX_RESPOSTAS)}
    dados = d.get('skus') if isinstance(d.get('skus'), dict) else {}
    saida = {}
    for s in lista:
        x = dados.get(s) if isinstance(dados.get(s), dict) else {}
        base = [{'topico': _txt(b.get('topico'), LIM['topico']), 'texto': _txt(b.get('texto'), LIM['base'])} for b in (x.get('base') if isinstance(x.get('base'), list) else []) if isinstance(b, dict) and _txt(b.get('texto'), 1)][:MAX_TOPICOS]
        saida[s] = {'encontrado': x.get('encontrado') is True, 'familia': _txt(x.get('familia'), 80), 'regras_especiais': _txt(x.get('regras_especiais'), LIM['especiais']),
                    'base_encontrada': x.get('base_encontrada') is True, 'base': base}
    agora = time.monotonic()
    with _LOCK:
        _CACHE['geral'] = (geral, agora)
        for s, x in saida.items():
            _CACHE['sku:' + s] = (x, agora)
    return {'geral': geral, 'skus': saida}


def ler_guardado(skus):
    """Igual a `ler`, mas reaproveita o que foi lido há menos de 10 minutos. O painel "O que a planilha diz" lê sempre de novo."""
    lista, agora = _limpar_skus(skus), time.monotonic()
    with _LOCK:
        achados = {k: _CACHE[k][0] for k in ['geral'] + ['sku:' + s for s in lista] if k in _CACHE and agora - _CACHE[k][1] < TTL}
    if len(achados) == len(lista) + 1:
        return {'geral': achados['geral'], 'skus': {s: achados['sku:' + s] for s in lista}}
    return ler(lista)


def _agrupar(pares):
    """[(rótulos, texto)] juntando os textos iguais, para a mesma regra não ir repetida para a IA."""
    grupos = {}
    for rotulo, texto in pares:
        grupos.setdefault(texto, []).append(rotulo)
    return [(', '.join(rotulos), texto) for texto, rotulos in grupos.items()]


def para_prompt(dados, pergunta=''):
    """Texto para a IA, na ordem de prioridade da planilha. Vazio se não há nada útil."""
    g, partes = dados['geral'], []
    if g['prompt']:
        partes.append('INSTRUÇÕES DO DONO DA LOJA:\n' + g['prompt'])
    if g['regras']:
        partes.append('REGRAS GERAIS:\n' + '\n'.join('- ' + r for r in g['regras']))
    if g['respostas']:
        partes.append('RESPOSTAS PADRÃO (use quando a pergunta for sobre o tema):\n' + '\n\n'.join(g['respostas']))
    regras = ['REGRAS ESPECIAIS DO SKU %s (prioridade máxima):\n%s' % x for x in _agrupar((s, x['regras_especiais']) for s, x in dados['skus'].items() if x['regras_especiais'])]
    if regras:
        ficam, fora = aprendizado.recortar(regras, pergunta, MAX_ESPECIAIS_TOTAL)
        partes += ficam + (['(há regras de outros %d SKUs deste anúncio que não couberam aqui)' % fora] if fora else [])
    familias = {}
    for x in dados['skus'].values():
        if x['base']:
            familias.setdefault(x['familia'], x['base'])             # a base é da família: vai uma vez só
    for familia, base in familias.items():
        ficam, fora = aprendizado.recortar(['%s: %s' % (b['topico'], b['texto']) for b in base], pergunta, MAX_BASE_TOTAL)
        partes.append('BASE DE CONHECIMENTO DA FAMÍLIA %s:\n%s%s' % (familia, '\n'.join(ficam), '\n(tópicos sem ligação com a pergunta foram omitidos)' if fora else ''))
    return '\n\n'.join(partes)
