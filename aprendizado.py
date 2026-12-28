"""Memória da IA das Perguntas: o que o operador ensina (orientações) e as respostas já enviadas. Sem Flask.

Fica na aba "Aprendizado IA" da planilha Banco de Dados ML Hub (trecho em apps_script/ia_aprendizado.gs; mesmo EXP_SHEETS_URL).
Nada aqui escreve no Mercado Livre. Uma linha por ID: repetir a gravação só atualiza a mesma linha.
"""
import hashlib
import re
import threading
import time
import unicodedata

import envios
import fontes
import skus

ESCOPOS = {'sku': 'SKU', 'familia': 'Família', 'geral': 'Todos'}
SO_AGORA = 'agora'              # orientação que vale só para este rascunho e não é guardada
ORIGENS = ('IA_SEM_MUDANCA', 'IA_EDITADA', 'MANUAL')
MAX_ORIENTACAO = 600
MAX_ORIENTACOES, MAX_EXEMPLOS = 12, 3
SEMELHANCA_MINIMA = 0.34
TTL = 600
_FALTA = ('A memória da IA ainda não está ligada na planilha: falta colar o trecho apps_script/ia_aprendizado.gs no Apps Script '
          'da planilha Banco de Dados ML Hub e publicar uma Nova versão.')
_CACHE, _LOCK = {}, threading.Lock()
_VAZIAS = set('a o as os um uma de do da dos das em no na nos nas e ou que com para pra por se ao eu voce voces vc vcs meu minha esse essa este esta isso isto ele ela '
              'bom boa dia tarde noite ola oi obrigado obrigada amigo favor gostaria saber quero queria tem ter vem sao ser foi mais sim nao qual quais como quanto quantos'.split())


# ---------- semelhança entre textos (sem gastar IA) ----------
def palavras(texto):
    """Palavras que importam, sem acento e só com o começo (comprimento/comprimentos contam como iguais)."""
    t = unicodedata.normalize('NFKD', str(texto or '')).encode('ascii', 'ignore').decode().lower()
    return {p[:6] for p in re.findall(r'[a-z0-9]+', t) if p not in _VAZIAS and (len(p) > 2 or p.isdigit())}


def semelhanca(a, b):
    a, b = palavras(a), palavras(b)
    return len(a & b) / (len(a | b) or 1)


def recortar(blocos, pergunta, limite):
    """(blocos que cabem, quantos ficaram de fora). Cabendo tudo, vai tudo; senão ficam o primeiro e os mais ligados à pergunta."""
    if sum(map(len, blocos)) <= limite:
        return blocos, 0
    alvo = palavras(pergunta)
    ordem = sorted(range(len(blocos)), key=lambda i: (-len(alvo & palavras(blocos[i])), i))
    ordem.remove(0)
    ficam, soma = [], 0
    for i in [0] + ordem:
        if soma + len(blocos[i]) <= limite:
            ficam.append(i)
            soma += len(blocos[i])
    if not ficam:
        return [blocos[0][:limite]], len(blocos) - 1
    return [blocos[i] for i in sorted(ficam)], len(blocos) - len(ficam)


# ---------- planilha ----------
def _linha(x):
    return {c: str(x.get(c) if x.get(c) is not None else '').strip() for c in ('id', 'data', 'tipo', 'escopo', 'chave', 'mlb', 'pergunta', 'texto', 'origem')}


def ler(forcar=False):
    """[linhas ativas]. Falha na planilha: usa a última leitura, se houver; senão, erro claro."""
    with _LOCK:
        guardado = _CACHE.get('linhas')
    if guardado and not forcar and time.monotonic() - guardado[1] < TTL:
        return guardado[0]
    try:
        d = fontes._sheets_post({'acao': 'ia_aprendizado_ler'}, tentativas=2, falta=_FALTA)
    except fontes.FonteIndisponivel:
        if guardado:
            return guardado[0]
        raise
    linhas = [_linha(x) for x in d.get('linhas') or [] if isinstance(x, dict) and x.get('id') and x.get('texto')]
    with _LOCK:
        _CACHE['linhas'] = (linhas, time.monotonic())
    return linhas


def _guardar(registro):
    fontes._sheets_post({'acao': 'ia_aprendizado_gravar', 'registro': registro}, tentativas=2, falta=_FALTA)   # mesmo ID = mesma linha: repetir é seguro
    with _LOCK:
        if _CACHE.get('linhas'):
            linhas, quando = _CACHE['linhas']
            _CACHE['linhas'] = ([x for x in linhas if x['id'] != registro['id']] + [_linha(registro)], quando)
    return registro['id']


def _id(*partes):
    return hashlib.sha256('|'.join(map(str, partes)).encode()).hexdigest()[:16]


def validar_orientacao(c):
    """(texto, escopo) da orientação do operador. Texto vazio = pedido comum, sem orientação."""
    texto, escopo = str(c.get('orientacao') or '').replace('\r\n', '\n').strip(), str(c.get('escopo') or 'sku')
    if escopo not in ESCOPOS and escopo != SO_AGORA:
        raise envios.ArquivoInvalido('Escolha para o que a orientação vale.')
    if len(texto) > MAX_ORIENTACAO:
        raise envios.ArquivoInvalido('A orientação passou de %d caracteres. Escreva mais curto.' % MAX_ORIENTACAO)
    return texto, escopo


def guardar_orientacao(ctx, texto, escopo):
    """Guarda a orientação e devolve {id, escopo, texto}, com o escopo usado. Sem família conhecida, vale para o SKU; sem SKU, para o anúncio."""
    if escopo == 'familia' and not ctx['familias']:
        escopo = 'sku'
    chave = {'geral': '', 'familia': ' | '.join(ctx['familias']), 'sku': ' | '.join(ctx['skus']) or ctx['mlb']}[escopo]
    ident = _guardar({'id': _id('ORIENTACAO', escopo, chave, texto), 'tipo': 'ORIENTACAO', 'escopo': escopo, 'chave': chave, 'mlb': ctx['mlb'], 'conta': ctx['conta'],
              'pergunta': ctx['pergunta'][:1000], 'texto': texto, 'origem': '', 'rascunho': ''})
    return {'id': ident, 'escopo': ESCOPOS[escopo], 'texto': texto}


def guardar_resposta(ctx, resposta, rascunho):
    """Guarda a resposta que foi MESMO enviada e se o rascunho da IA serviu. Devolve a origem."""
    rascunho = str(rascunho or '').strip()[:2000]
    origem = 'MANUAL' if not rascunho else 'IA_SEM_MUDANCA' if ' '.join(rascunho.split()) == ' '.join(resposta.split()) else 'IA_EDITADA'
    _guardar({'id': _id('RESPOSTA', ctx['conta'], ctx['pid']), 'tipo': 'RESPOSTA', 'escopo': 'sku', 'chave': ' | '.join(ctx['skus']) or ctx['mlb'], 'mlb': ctx['mlb'],
              'conta': ctx['conta'], 'pergunta': ctx['pergunta'][:1000], 'texto': resposta[:2000], 'origem': origem, 'rascunho': rascunho if origem == 'IA_EDITADA' else ''})
    return origem


def esquecer(ident):
    ident = str(ident or '')
    if not re.match(r'^[0-9a-f]{16}$', ident):
        raise envios.ArquivoInvalido('Orientação inválida.')
    fontes._sheets_post({'acao': 'ia_aprendizado_esquecer', 'id': ident}, tentativas=2, falta=_FALTA)
    with _LOCK:
        if _CACHE.get('linhas'):
            linhas, quando = _CACHE['linhas']
            _CACHE['linhas'] = ([x for x in linhas if x['id'] != ident], quando)


def placar(linhas):
    """Quanto a IA está acertando: das últimas 50 respostas enviadas a partir de um rascunho, quantas foram sem mudança."""
    usadas = [x for x in linhas if x['tipo'] == 'RESPOSTA' and x['origem'] in ('IA_SEM_MUDANCA', 'IA_EDITADA')][-50:]
    return {'orientacoes': sum(x['tipo'] == 'ORIENTACAO' for x in linhas), 'rascunhos_usados': len(usadas), 'sem_mudanca': sum(x['origem'] == 'IA_SEM_MUDANCA' for x in usadas)}


# ---------- o que vale para esta pergunta ----------
def _chaves(texto):
    return {skus.esqueleto(p) for p in str(texto or '').split('|')} - {''}


def orientacoes_para(linhas, ctx):
    """Orientações que valem aqui, da mais específica para a mais geral e, dentro disso, da mais nova para a mais velha."""
    meus, familias = _chaves(' | '.join(ctx['skus'] + [ctx['mlb']])), _chaves(' | '.join(ctx['familias']))
    valem = []
    for i, x in enumerate(linhas):
        if x['tipo'] != 'ORIENTACAO':
            continue
        if x['escopo'] == 'geral':
            nivel = 2
        elif x['escopo'] == 'familia' and _chaves(x['chave']) & familias:
            nivel = 1
        elif x['escopo'] == 'sku' and _chaves(x['chave']) & meus:
            nivel = 0
        else:
            continue
        valem.append((nivel, -i, x))
    if len(valem) > MAX_ORIENTACOES:         # muitas: ficam as mais ligadas à pergunta
        valem = sorted(valem, key=lambda v: (-semelhanca(ctx['pergunta'], v[2]['pergunta'] + ' ' + v[2]['texto']), v[0], v[1]))[:MAX_ORIENTACOES]
    return [x for _, _, x in sorted(valem, key=lambda v: v[:2])]


def exemplos_para(linhas, historico, ctx):
    """Até 3 respostas já enviadas a perguntas parecidas: do mesmo SKU (planilha) ou do mesmo anúncio (histórico do Mercado Livre)."""
    meus = _chaves(' | '.join(ctx['skus'] + [ctx['mlb']]))
    candidatas = [(x['pergunta'], x['texto']) for x in reversed(linhas) if x['tipo'] == 'RESPOSTA' and _chaves(x['chave']) & meus] + list(historico)
    notas, vistas = [], set()
    for i, (p, r) in enumerate(candidatas):
        nota = semelhanca(ctx['pergunta'], p)
        if nota >= SEMELHANCA_MINIMA and p not in vistas:
            vistas.add(p)
            notas.append((-nota, i, p, r))
    return [(p, r) for _, _, p, r in sorted(notas)[:MAX_EXEMPLOS]]


def para_prompt(orientacoes, exemplos):
    partes = []
    if orientacoes:
        partes.append('ORIENTAÇÕES DO OPERADOR (o que já foi ensinado; a de cima vale mais):\n' + '\n'.join('- [%s] %s' % (ESCOPOS[x['escopo']], x['texto']) for x in orientacoes))
    if exemplos:
        partes.append('RESPOSTAS JÁ ENVIADAS A PERGUNTAS PARECIDAS:\n' + '\n'.join('P: %s\nR: %s' % (p[:300], r[:500]) for p, r in exemplos))
    return '\n\n'.join(partes)
