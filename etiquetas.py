"""Aba Etiquetas: reformata o PDF de etiquetas exportado do UpSeller (10x15).

Cada etiqueta nova (10x15, deitada) tem a etiqueta original numa metade e, na outra, o SKU grande em letras normais
(sem os disfarces @ = A, Ɛ = E…), a quantidade em destaque e, se a etiqueta tem mais de um produto, cada um numa faixa.
Em letra pequena: plataforma/conta (ML19, ML44, Shopee, TikTok), nº do pedido do marketplace, nº da etiqueta na
sequência e data/hora da coleta. As etiquetas saem em ordem alfabética de SKU, agrupadas pelo começo do SKU (família).

Nada é gravado: o PDF chega, é lido em memória e o PDF novo volta para o navegador. Sem Flask aqui.
"""
import os as _os
import re
import unicodedata

import pymupdf as fitz   # PyMuPDF

import elisson
import fontes
import skus

MM = 72 / 25.4
LARG, ALT = 150 * MM, 100 * MM           # etiqueta deitada (a página sai em pé, 100x150 mm, girada)
MAX_PAGINAS = 600
MAX_ITENS = 8                            # produtos mostrados numa etiqueta (o resto vira "+N produtos")


class PdfInvalido(ValueError):
    pass


# ---------------------------------------------------------------- texto
_DISFARCES = {'@': 'A', '$': 'S', '!': 'I', '|': 'I', '€': 'E', '£': 'E', '§': 'S', 'ª': 'A', '°': 'O', 'º': 'O', 'ø': 'O', 'Ø': 'O'}


def zero_ou_o(t):
    """No SKU do ML o 0 e o O são trocados de propósito (DR£N0_1OO_1O = DRENO_100_10). Cada 0/O vira o que combina
    com o vizinho: depois de número é zero, depois de letra é O; no começo de um pedaço, olha o próximo."""
    saida = []
    for i, c in enumerate(t):
        if c in '0O':
            ant = saida[-1] if saida else ''
            prox = t[i + 1] if i + 1 < len(t) else ''
            if ant.isdigit():
                c = '0'
            elif ant.isalpha():
                c = 'o' if ant.islower() else 'O'
            elif prox.isdigit():
                c = '0'
            elif prox.isalpha() and prox not in '0O':
                c = 'O'
        saida.append(c)
    return ''.join(saida)


def sku_legivel(s):
    """'SUPƐR_PR0_M@RF_1OOml' -> 'SUPER_PRO_MARF_100ml': troca os disfarces por letras normais (@ = A, £/Ɛ = E, ! = I,
    letras gregas/cirílicas), acerta 0/O pelo vizinho (`zero_ou_o`), tira acentos e o que não for letra, número ou
    separador simples."""
    saida = []
    for c in str(s or ''):
        c = _DISFARCES.get(c, c)
        if not c.isascii():
            minuscula = c.islower()
            c = skus._letra_parecida(c)
            c = c.lower() if minuscula else c
            c = ''.join(x for x in unicodedata.normalize('NFKD', c) if not unicodedata.combining(x))
        saida.append(c if c.isascii() else '')
    t = ''.join(saida)
    t = re.sub(r'[^A-Za-z0-9_\-/.,+ ]', '', t)
    return zero_ou_o(re.sub(r'\s+', ' ', t).strip())


def texto_legivel(s):
    """Descrição: mantém acentos do português (a fonte da etiqueta tem), troca só o que a fonte não desenha."""
    saida = []
    for c in str(s or ''):
        if ord(c) > 255:
            minuscula = c.islower()
            c = skus._letra_parecida(c)
            c = c.lower() if minuscula else c
            c = ''.join(x for x in unicodedata.normalize('NFKD', c) if not unicodedata.combining(x))
            c = c if all(ord(x) < 256 for x in c) else ''
        saida.append(c)
    return re.sub(r'\s+', ' ', ''.join(saida)).strip()


def grupo_do_sku(sku):
    """Família para separar: as letras do começo do SKU (VP40_40M2 -> VP). Sem letras no começo: o 1º pedaço."""
    e = skus.esqueleto(sku)
    m = re.match(r'[A-Z]+', e)
    if m:
        return m.group(0)
    return (e.split('_') or [''])[0] or 'SEM SKU'


def _grupo_dos_itens(itens):
    return grupo_do_sku(min(itens, key=lambda i: skus.esqueleto(i['sku']))['sku']) if itens else 'SEM SKU'


# ---------------------------------------------------------------- leitura
_RE_RODAPE = re.compile(r'SKU\s*:\s*(\d+)\s*;\s*Total\s*Items?\s*:\s*(\d+)\s*;?(.*)$', re.I | re.S)
_RE_UPSELLER = re.compile(r'#?\b(UP[0-9A-Z]{8,14})\b')
_RE_VENDEDOR = re.compile(r'^\s*(.{3,80}?)\s*#(\d{6,12})\s*$', re.M)
# Conta pelo remetente da etiqueta do ML ("MOGICOR DISTRIBUIDORA LTD #1259113738"): vale mesmo sem acesso ao ML.
# MOGICOR = ML44 (conferido no UpSeller em 03/12/2026: pedido UP51AX068021 da loja "Mercado Livre 44");
# VEDAPRO = ML19 (confirmado pelo dono em 03/12/2026). A consulta ao ML, quando funciona, confirma ou corrige.
CONTA_POR_VENDEDOR = {'1259113738': 'ML44', '201547462': 'ML19'}
CONTA_POR_NOME = (('MOGICOR', 'ML44'), ('VEDAPRO', 'ML19'))
_RE_ENVIO = re.compile(r'Envio\s*:?\s*(\d[\d\s]{8,14}\d)', re.I)
_RE_DESPACHAR = re.compile(r'Despachar\s*:\s*([^\n]{3,30})', re.I)
_RE_DEADLINE = re.compile(r'Deadline\s*:\s*(\d{2}/\d{2}/\d{4})', re.I)
_RE_SHOPEE_PED = re.compile(r'\b(\d{6}[0-9A-Z]{8})\b')
_RE_TIKTOK_PED = re.compile(r'\b(\d{17,19})\b')


def pedido_shopee(texto):
    """Nº do pedido da Shopee impresso na etiqueta ('261208AR01HTB5' = data aammdd + 8 letras/números), ou ''.
    Confere a data e exige letra no meio, para um CNPJ ou outro número de 14 dígitos não passar por pedido; só com
    dígitos vale apenas logo depois de "Pedido:"."""
    t = (texto or '').upper()
    m = re.search(r'PEDIDO\s*:?\s*(\d{6}[0-9A-Z]{8})\b', t)
    for sn in ([m.group(1)] if m else []) + [x for x in _RE_SHOPEE_PED.findall(t) if re.search('[A-Z]', x)]:
        if 1 <= int(sn[2:4]) <= 12 and 1 <= int(sn[4:6]) <= 31:
            return sn
    return ''


def plataforma(texto):
    t = texto.lower()
    if 'tiktok' in t or 'tik tok' in t:
        return 'TIKTOK'
    if 'shopee' in t or 'spx' in t:
        return 'SHOPEE'
    # Na etiqueta padrão da Shopee o nome "Shopee" é desenho (não é texto) e ela traz "Envio previsto": sem olhar o nº do
    # pedido ela passava por etiqueta do Mercado Livre.
    if pedido_shopee(texto) and not _RE_ENVIO.search(texto) and not _RE_DESPACHAR.search(texto) and not conta_do_remetente(texto):
        return 'SHOPEE'
    if 'mercado' in t or 'envio' in t or 'despachar' in t:
        return 'ML'
    return ''


def _separa_itens(resto):
    """'1. A (var) / título *2 2. B / título *1' -> [(corpo, qtd)]. Os números precisam vir em sequência (1., 2., 3.…),
    para um "2." dentro do título não virar produto novo. O "*N" pode cair em qualquer ponto do trecho (o PDF às vezes
    escreve a quantidade antes da 2ª linha do título)."""
    marcas, esperado = [], 1
    for m in re.finditer(r'(?:^|\s)(\d{1,2})\.\s', resto):
        if int(m.group(1)) != esperado:
            continue
        if marcas and not re.search(r'\*\s*\d', resto[marcas[-1].end():m.start()]):
            continue            # o produto anterior ainda não teve o "*N": este "2." é parte do título
        marcas.append(m)
        esperado += 1
    saida = []
    for k, m in enumerate(marcas):
        fim = marcas[k + 1].start() if k + 1 < len(marcas) else len(resto)
        trecho = resto[m.end():fim]
        q = re.search(r'\*\s*(\d{1,4})\b', trecho)
        if not q:
            continue
        corpo = re.sub(r'\(\s*\)', ' ', trecho[:q.start()] + ' ' + trecho[q.end():]).strip()     # 'SKU (Branco) ( *2 )'
        saida.append((re.sub(r'\s+', ' ', corpo), int(q.group(1))))
    return saida


def _item(corpo, qtd):
    """'VP4O_15m2 (Mantatec Vp50) / Tecido Estruturante…' -> SKU, variação e título."""
    esq, _, titulo = corpo.partition(' / ')
    var = ''
    # A variação vem separada por ESPAÇO: 'SKU (Branco)'. Parêntese colado no SKU ('..._1Om_(10un_CX_LUZ)') é parte do SKU:
    # antes ele virava 'variação' e a etiqueta grande saía sem o '(10un_CX_LUZ)' (kit conduíte sem as caixinhas, 12/2026).
    m = re.match(r'^(.*?)\s+\(([^()]*)\)\s*$', esq)
    if m and m.group(1).strip():
        esq, var = m.group(1), m.group(2)
    sku = esq.strip()
    return {'sku_original': sku, 'sku': sku_legivel(sku) or '(sem SKU)', 'variacao': texto_legivel(var),
            'descricao': texto_legivel(titulo), 'qtd': qtd}


def _rodape(texto):
    """Lê o rodapé do UpSeller (etiqueta personalizada 10x15):
    'SKU: 2; Total Items: 3; #UP…; Deadline:07/12/2026' e depois '1. SKU (variação) / título *2  2. SKU-B / título *1'."""
    m = _RE_RODAPE.search(texto)
    if not m:
        return None, []
    resto = m.group(3)
    resto = re.sub(r'#?UP[0-9A-Z]{8,14}\s*;?', ' ', resto)
    resto = re.sub(r'Deadline\s*:\s*[\d/]+\s*;?', ' ', resto, flags=re.I)
    resto = re.sub(r'\s+', ' ', resto).strip()
    itens = [_item(c, q) for c, q in _separa_itens(resto)]
    return {'skus': int(m.group(1)), 'total': int(m.group(2))}, itens


def conta_do_remetente(texto):
    """ML19/ML44 pelo remetente impresso na etiqueta do ML ('' se não reconhecer)."""
    for nome, num in _RE_VENDEDOR.findall(texto or ''):
        if num in CONTA_POR_VENDEDOR:
            return CONTA_POR_VENDEDOR[num]
        for chave, conta in CONTA_POR_NOME:
            if chave in nome.upper():
                return conta
    return ''


_RE_DECLARACAO = re.compile(r'DECLARA[ÇC][ÃA]O\s+DE\s+CONTE[ÚU]DO', re.I)
_RE_RASTREIO = re.compile(r'Rastreamento\s*:\s*([0-9A-Z]{8,30})', re.I)


def _sem_acento(s):
    return unicodedata.normalize('NFKD', s or '').encode('ascii', 'ignore').decode().upper()


def _sku_da_celula(palavras):
    """SKU da coluna: o que está na mesma linha fica com espaço, a quebra de linha (que corta no meio da palavra) não.
    'DROP_BP5' + '0 80 m2' = 'DROP_BP50 80 m2' (antes virava 'DROP_BP5080m2' e a etiqueta de 80 m² era barrada)."""
    linhas = []
    for w in sorted(palavras, key=lambda w: (w[1], w[0])):
        if linhas and abs(w[1] - linhas[-1][0][1]) < 3:
            linhas[-1].append(w)
        else:
            linhas.append([w])
    return ''.join(' '.join(w[4] for w in sorted(ln, key=lambda w: w[0])) for ln in linhas)


def _qtd_da_celula(palavras):
    """Quantidade escrita na coluna QTD: '2', 'x2', '( *2 )', '2.0' ou '2 un'. 0 se não houver um número inteiro.
    No PDF real do UpSeller a quantidade maior que 1 vem como '（3）', com parênteses largos (U+FF08/U+FF09): o NFKC troca
    esses sinais e números largos pelos comuns."""
    texto = ' '.join(w[4] for w in sorted(palavras, key=lambda w: (round(w[1]), w[0])))
    texto = unicodedata.normalize('NFKC', texto)
    m = re.match(r'^[(\s]*[x*×]?\s*(\d{1,4})(?:[.,]0+)?(?![\d.,])', texto, re.I)
    return int(m.group(1)) if m else 0


def itens_declaracao(pg):
    """Produtos da tabela "Identificação dos bens" da Declaração de Conteúdo do UpSeller (página que vem logo depois
    da etiqueta padrão do ML e traz o SKU que a etiqueta não tem). Lê pela posição das palavras, porque o SKU
    quebra de linha no meio ('DROP_BP5' + '0_10m2'). [] se a tabela não for reconhecida.
    A quantidade é procurada pelo MEIO da palavra, não pelo topo: em letra maior ou negrito ela começa acima da linha
    do produto e se perdia (a etiqueta ficava parada como "o PDF não trouxe o SKU"). Aceita '2', 'x2', '*2', '( *2 )' e
    '2.0'. Se falta ler algum produto, ou o "Total" impresso não é nem a soma
    das unidades nem o nº de produtos, devolve [] e a etiqueta para: quantidade errada não sai."""
    palavras = pg.get_text('words') or []
    cab = {}
    for w in palavras:
        nome = _sem_acento(w[4]).rstrip(':')
        if nome in ('SKU', 'DESCRICAO', 'VARIACAO', 'QTD') and nome not in cab:
            cab[nome] = w
    if len(cab) < 4:
        return []
    topo = max(w[3] for w in cab.values())
    x_sku, x_desc, x_var, x_qtd = (cab[k][0] - 2 for k in ('SKU', 'DESCRICAO', 'VARIACAO', 'QTD'))
    meio = lambda w: (w[1] + w[3]) / 2
    rodape = min((w for w in palavras if w[1] > topo and _sem_acento(w[4]).rstrip(':') == 'TOTAL' and w[0] >= x_var), key=lambda w: w[1], default=None)
    fim = rodape[1] if rodape else pg.rect.height
    corpo = [w for w in palavras if topo - 1 < w[1] and w[3] <= fim + 1]
    col_qtd = [w for w in palavras if w[0] > x_var and w[2] >= x_qtd and topo < meio(w) < fim]
    linhas = sorted((w for w in corpo if w[2] <= x_sku and w[4].isdigit()), key=lambda w: w[1])
    itens = []
    for k, ln in enumerate(linhas):
        y0 = ln[1] - 1
        y1 = linhas[k + 1][1] - 1 if k + 1 < len(linhas) else fim
        cel = sorted((w for w in corpo if y0 <= w[1] < y1), key=lambda w: (round(w[1]), w[0]))
        sku = _sku_da_celula([w for w in cel if x_sku <= w[0] < x_desc])
        desc = ' '.join(w[4] for w in cel if x_desc <= w[0] < x_var)
        var = ' '.join(w[4] for w in cel if x_var <= w[0] and w[2] < x_qtd)
        qtd = _qtd_da_celula([w for w in col_qtd if y0 <= meio(w) < y1])
        if not sku or not qtd:
            continue
        itens.append({'sku_original': sku, 'sku': sku_legivel(sku) or '(sem SKU)', 'variacao': texto_legivel(var),
                      'descricao': texto_legivel(desc), 'qtd': qtd})
    if rodape:
        total = _qtd_da_celula([w for w in palavras if w[0] > rodape[2] and abs(meio(w) - meio(rodape)) < 6])
        if len(itens) != len(linhas) or (total and total not in (sum(i['qtd'] for i in itens), len(linhas))):
            return []
    return itens


def _ler_pagina(pg, n):
    texto = pg.get_text('text') or ''
    if _RE_DECLARACAO.search(texto):
        r = _RE_RASTREIO.search(texto)
        ups = _RE_UPSELLER.search(texto)
        return {'pagina': n, 'declaracao': True, 'itens': itens_declaracao(pg),
                'rastreio': r.group(1) if r else '', 'upseller': ups.group(1) if ups else '', 'sinais': elisson.sinais(texto)}
    cont, itens = _rodape(texto)
    plat = plataforma(texto)
    env = _RE_ENVIO.search(texto)
    pedido = ''
    if plat == 'SHOPEE':
        pedido = pedido_shopee(texto)
    elif plat == 'TIKTOK':
        m = _RE_TIKTOK_PED.search(texto)
        pedido = m.group(1) if m else ''
    ups = _RE_UPSELLER.search(texto)
    desp = _RE_DESPACHAR.search(texto)
    dl = _RE_DEADLINE.search(texto)
    return {
        'pagina': n, 'plataforma': plat, 'conta': conta_do_remetente(texto) if plat == 'ML' else {'SHOPEE': 'Shopee', 'TIKTOK': 'TikTok'}.get(plat, ''),
        'itens': itens, 'total_itens': (cont or {}).get('total') or sum(i['qtd'] for i in itens),
        'envio': re.sub(r'\s', '', env.group(1)) if env else '', 'pedido': pedido, 'upseller': ups.group(1) if ups else '',
        'despachar': desp.group(1).strip() if desp else '', 'deadline': dl.group(1) if dl else '',
        'grupo': _grupo_dos_itens(itens), 'lido': bool(itens), 'sinais': elisson.sinais(texto),
    }


def abrir(dados):
    if not dados or not dados[:1024].lstrip().startswith(b'%PDF'):
        raise PdfInvalido('Este arquivo não é um PDF. No UpSeller, imprima/baixe as etiquetas em PDF e anexe aqui.')
    try:
        doc = fitz.open(stream=dados, filetype='pdf')
    except Exception:
        raise PdfInvalido('Não consegui abrir o PDF. Baixe de novo no UpSeller e tente outra vez.')
    if doc.needs_pass:
        raise PdfInvalido('O PDF está protegido por senha.')
    if doc.page_count == 0:
        raise PdfInvalido('O PDF está vazio.')
    if doc.page_count > MAX_PAGINAS:
        raise PdfInvalido('O PDF tem %d páginas; o máximo é %d de cada vez. Divida em partes no UpSeller.' % (doc.page_count, MAX_PAGINAS))
    return doc


def ler(dados):
    """Lista das etiquetas do PDF (uma por página), já na ordem de separação, com `seq` (1..N)."""
    doc = abrir(dados)
    try:
        paginas = [_ler_pagina(doc[i], i) for i in range(doc.page_count)]
    finally:
        doc.close()
    return ordenar(juntar_declaracoes(paginas))


def juntar_declaracoes(paginas):
    """Tira as páginas de Declaração de Conteúdo da lista e passa os produtos delas para a etiqueta do mesmo pedido:
    pelo nº do UpSeller (impresso nas duas), pelo nº de rastreio (= nº do envio do ML) ou, sem nenhum dos dois, pela
    etiqueta logo antes. O SKU que já veio na própria etiqueta (personalizada) manda."""
    etqs = [p for p in paginas if not p.get('declaracao')]
    for k, d in enumerate(paginas):
        if not d.get('declaracao'):
            continue
        alvo = None
        if d['upseller']:
            alvo = next((e for e in etqs if e.get('upseller') == d['upseller']), None)
        if alvo is None and d['rastreio']:
            alvo = next((e for e in etqs if e.get('envio') and e['envio'] == d['rastreio']), None)
        if alvo is None and k > 0 and not paginas[k - 1].get('declaracao') and not paginas[k - 1].get('upseller') and not d['upseller']:
            alvo = paginas[k - 1]
        if alvo is None:
            continue
        alvo['tem_declaracao'] = True
        alvo['sinais'] = elisson.juntar_sinais(alvo.get('sinais') or {}, d.get('sinais') or {})
        if alvo.get('itens') or not d['itens']:
            continue
        alvo['itens'] = d['itens']
        alvo['total_itens'] = sum(i['qtd'] for i in d['itens'])
        alvo['grupo'] = _grupo_dos_itens(d['itens'])
        alvo['lido'] = True
        alvo['sku_da_declaracao'] = True
    return etqs


def chave_ordem(e):
    """Lidas primeiro, por família e SKU (ordem alfabética, sem diferença de disfarces); sem SKU no fim, na ordem do PDF."""
    if not e.get('itens'):
        return (1, '', '', 0, e.get('pagina', 0))
    primeiros = sorted(skus.esqueleto(i['sku']) for i in e['itens'])
    return (0, e.get('grupo') or '', primeiros[0], len(e['itens']), e.get('pagina', 0))


def ordenar(etqs):
    etqs = sorted(etqs, key=chave_ordem)
    for n, e in enumerate(etqs, 1):
        e['seq'] = n
    return etqs


def resumo(etqs):
    por = {}
    for e in etqs:
        chave = e.get('plataforma') or 'Outra'
        por[chave] = por.get(chave, 0) + 1
    return {'etiquetas': len(etqs), 'sem_sku': sum(1 for e in etqs if not e.get('itens')), 'por_plataforma': por,
            'varios_produtos': sum(1 for e in etqs if len(e.get('itens') or []) > 1),
            'mantas': sum(1 for e in etqs if mantas_do_pedido(e)[0]),
            'manta_fora': sorted({s for e in etqs for s in mantas_do_pedido(e)[1]})}


# ---------------------------------------------------------------- desenho
_PASTA_FONTES = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), 'fontes_pdf')
FONTE, NEGRITO = 'djv', 'djvb'           # DejaVu Sans (licença livre, ver fontes_pdf/LICENCA.txt): tem os acentos e é bem legível
_ARQ_FONTES = {FONTE: 'DejaVuSans.ttf', NEGRITO: 'DejaVuSans-Bold.ttf'}
_FONTES = {}


def _fonte(nome):
    if nome not in _FONTES:
        _FONTES[nome] = fitz.Font(fontfile=_os.path.join(_PASTA_FONTES, _ARQ_FONTES[nome]))
    return _FONTES[nome]


_LARG_1 = {}


def _larg(texto, fonte, tam):
    """Largura do texto. A largura cresce na mesma proporção da letra: mede uma vez em tamanho 1 e guarda (medir é lento
    e o ajuste do tamanho mede o mesmo texto centenas de vezes; sem isso o PDF passava do tempo no Render)."""
    k = (fonte, texto)
    w = _LARG_1.get(k)
    if w is None:
        if len(_LARG_1) > 50000:
            _LARG_1.clear()
        w = _LARG_1[k] = _fonte(fonte).text_length(texto, fontsize=1)
    return w * tam


def _pedacos(texto, sku):
    """Onde a linha pode quebrar: nos espaços; no SKU, também depois de _ - / . (nunca no meio de um pedaço, se der)."""
    if sku:
        return re.findall(r'[^_\-/. ]+[_\-/. ]*|[_\-/. ]+', texto)
    return [p + ' ' for p in texto.split(' ')]


def _quebra(texto, fonte, tam, largura, sku=False, cortes=None):
    """Quebra em linhas. `cortes` (lista) recebe True se alguma palavra precisou ser cortada no meio."""
    linhas, atual = [], ''
    for pedaco in _pedacos(texto, sku):
        if _larg((atual + pedaco).rstrip(), fonte, tam) <= largura:
            atual += pedaco
            continue
        if atual.strip():
            linhas.append(atual.rstrip())
        atual = ''
        while _larg(pedaco.rstrip(), fonte, tam) > largura and len(pedaco.rstrip()) > 1:    # pedaço maior que a linha: corta
            if cortes is not None:
                cortes.append(True)
            k = len(pedaco)
            while k > 1 and _larg(pedaco[:k], fonte, tam) > largura:
                k -= 1
            linhas.append(pedaco[:k])
            pedaco = pedaco[k:]
        atual = pedaco
    if atual.strip():
        linhas.append(atual.rstrip())
    return linhas


def _cabe(texto, fonte, largura, altura, maximo, minimo=6, max_linhas=4, sku=False):
    """Maior tamanho de letra em que o texto cabe na caixa (quebrando em linhas). No SKU, só aceita cortar uma palavra
    no meio (GRANITI/NA) se nem no menor tamanho ela couber inteira."""
    tam = maximo
    while tam > minimo:
        cortes = []
        linhas = _quebra(texto, fonte, tam, largura, sku, cortes)
        if len(linhas) <= max_linhas and len(linhas) * tam * 1.16 <= altura and not (sku and cortes):
            return tam, linhas
        tam -= 0.5
    return minimo, _quebra(texto, fonte, minimo, largura, sku)[:max_linhas]


def _escreve(pg, x, y, linhas, fonte, tam, cor=(0, 0, 0), largura=None, centro=False):
    for ln in linhas:
        dx = 0
        if centro and largura:
            dx = (largura - _larg(ln, fonte, tam)) / 2
        y += tam * 0.86
        pg.insert_text((x + dx, y), ln, fontname=fonte, fontsize=tam, color=cor)
        y += tam * 0.30           # espaço entre linhas: o "_" no fim da linha não encosta na de baixo
    return y


def _texto_caixa(pg, rect, texto, fonte, maximo, minimo=6, cor=(0, 0, 0), centro=False, max_linhas=4, sku=False):
    tam, linhas = None, None
    if sku:          # SKU: o nº de linhas (quebrando no _ - / .) que deixa a letra MAIOR; só fica com menos linhas se a
        for n in range(1, max_linhas + 1):          # letra for quase do mesmo tamanho (até 8% menor)
            t, ls = _cabe(texto, fonte, rect.width, rect.height, maximo, minimo, n, True)
            if len(ls) > n or len(''.join(ls)) < len(texto.replace(' ', '')) - 1:
                continue
            if tam is None or t > tam * 1.08:
                tam, linhas = t, ls
    if tam is None:
        tam, linhas = _cabe(texto, fonte, rect.width, rect.height, maximo, minimo, max_linhas, sku)
    alt = len(linhas) * tam * 1.16
    return _escreve(pg, rect.x0, rect.y0 + max(0, (rect.height - alt) / 2), linhas, fonte, tam, cor, rect.width, centro)


def _area_original(src):
    """Recorte da etiqueta original: o que está desenhado na página acima do rodapé de SKUs do UpSeller, sem o cabeçalho
    (nº UP… e data) nem o "1/1"."""
    pagina = src.rect
    blocos = src.get_text('blocks') or []
    corte, topo = pagina.y1, pagina.y0
    for b in blocos:
        if _RE_RODAPE.search(b[4] or ''):
            corte = min(corte, b[1])
        elif re.match(r'^\s*#?UP[0-9A-Z]{8,}', b[4] or '') and b[3] < pagina.height * 0.15:
            topo = max(topo, b[3])            # cabeçalho "UP… data hora  1/50" fica de fora do recorte
    caixas = []
    try:
        for d in src.get_drawings():
            r = d.get('rect')
            if r and not (r.width >= pagina.width * 0.97 and r.height >= pagina.height * 0.97):     # a borda da página inteira não conta
                caixas.append(fitz.Rect(r))
    except Exception:
        pass
    try:
        for img in src.get_image_info():
            caixas.append(fitz.Rect(img['bbox']))
    except Exception:
        pass
    for b in blocos:
        t = (b[4] or '').strip()
        if re.match(r'^\d+/\d+$', t) or re.match(r'^#?UP[0-9A-Z]{8,}', t):
            continue
        caixas.append(fitz.Rect(b[:4]))
    limite = fitz.Rect(pagina.x0, topo, pagina.x1, corte)
    caixas = [c & limite for c in caixas]
    caixas = [c for c in caixas if not c.is_empty and c.width > 0.5 and c.height > 0.5]
    if not caixas:
        return limite if limite.height > pagina.height * 0.3 else pagina
    r = fitz.Rect(caixas[0])
    for c in caixas[1:]:
        r |= c
    r = fitz.Rect(r.x0 - 2, r.y0 - 2, r.x1 + 2, r.y1 + 2) & limite
    return r if r.width > pagina.width * 0.3 and r.height > pagina.height * 0.3 else pagina


def _qtd(pg, rect, qtd, destaque):
    """Quantidade: caixa preta com número branco quando é mais de 1 (para não passar batido)."""
    if destaque:
        pg.draw_rect(rect, color=(0, 0, 0), fill=(0, 0, 0), width=0)
        cor = (1, 1, 1)
    else:
        pg.draw_rect(rect, color=(0, 0, 0), width=2 if rect.height >= 30 else 1)
        cor = (0, 0, 0)
    num = str(qtd)
    if rect.height < 24:         # caixa miúda (etiqueta pequena com vários produtos): só o número
        _texto_caixa(pg, fitz.Rect(rect.x0 + 1, rect.y0 + 1, rect.x1 - 1, rect.y1 - 1), num, NEGRITO, rect.height * 0.85, 4, cor, centro=True, max_linhas=1)
        return
    rot = 'unidade' if qtd == 1 else 'unidades'
    tam_rot = max(4.5 if rect.height < 40 else 6, min(10, rect.height * 0.16))
    area_num = fitz.Rect(rect.x0 + 2, rect.y0 + 2, rect.x1 - 2, rect.y1 - tam_rot * 1.4)
    _texto_caixa(pg, area_num, num, NEGRITO, min(area_num.height * 0.95, 90), 8, cor, centro=True, max_linhas=1)
    _escreve(pg, rect.x0, rect.y1 - tam_rot * 1.35, [rot], FONTE, tam_rot, cor, rect.width, centro=True)


def _desenha_lado(pg, e, total, area, sku_max=64, qtd_max=70, linha2=None, impresso=''):
    """Metade do SKU da etiqueta grande. `impresso` = data e hora da impressão (terceira linha do cabeçalho)."""
    x0, y0, x1, y1 = area
    larg = x1 - x0
    # topo: conta · pedido  |  nº da etiqueta
    conta = e.get('conta') or ({'ML': 'ML'}.get(e.get('plataforma'), '') or '?')
    ped = e.get('pedido') or ''
    topo = conta + ('  ·  Pedido ' + ped if ped else ('  ·  Envio ' + e['envio'] if e.get('envio') else ''))
    seq = 'Nº %d/%d' % (e.get('seq', 0), total)
    tseq = _larg(seq, NEGRITO, 10)
    pg.insert_text((x1 - tseq, y0 + 9), seq, fontname=NEGRITO, fontsize=10)
    _texto_caixa(pg, fitz.Rect(x0, y0, x1 - tseq - 6, y0 + 12), texto_legivel(topo), FONTE, 8.5, 5, max_linhas=1)
    coleta = e.get('coleta') or ''
    if not coleta and e.get('despachar'):
        coleta = 'Despachar: ' + e['despachar']
    if linha2 is None:
        linha2 = ('Coleta: ' + coleta if coleta and not coleta.startswith('Despachar') else coleta)
    grupo = 'Grupo ' + (e.get('grupo') or '')
    tg = _larg(grupo, NEGRITO, 8)
    pg.insert_text((x1 - tg, y0 + 21), grupo, fontname=NEGRITO, fontsize=8)
    if linha2:
        _texto_caixa(pg, fitz.Rect(x0, y0 + 13, x1 - tg - 6, y0 + 24), texto_legivel(linha2), FONTE, 8.5, 5, max_linhas=1)
    base = 27
    if impresso:
        _texto_caixa(pg, fitz.Rect(x0, y0 + 25, x1, y0 + 35), 'Impresso em ' + impresso, FONTE, 8, 5, max_linhas=1)
        base = 37
    pg.draw_line((x0, y0 + base), (x1, y0 + base), color=(0, 0, 0), width=0.8)
    corpo = fitz.Rect(x0, y0 + base + 4, x1, y1)
    itens = e.get('itens') or []
    if not itens:
        _texto_caixa(pg, corpo, 'SKU NÃO VEIO NESTA ETIQUETA. No UpSeller, use a etiqueta personalizada 10x15 nesta logística.', NEGRITO, 18, 8, centro=True, max_linhas=6)
        return
    if len(itens) == 1:
        it = itens[0]
        alt_q = min(qtd_max, corpo.height * 0.36)
        desc = ' · '.join(x for x in (it.get('variacao'), it.get('descricao')) if x)
        tem_desc = bool(desc)
        area_sku = fitz.Rect(corpo.x0, corpo.y0, corpo.x1, corpo.y1 - alt_q - (24 if tem_desc else 6))
        _texto_caixa(pg, area_sku, it['sku'], NEGRITO, sku_max, 10, centro=True, max_linhas=3, sku=True)
        if tem_desc:
            _texto_caixa(pg, fitz.Rect(corpo.x0, area_sku.y1 + 1, corpo.x1, area_sku.y1 + 21), desc, FONTE, 8, 5, centro=True, max_linhas=2)
        q = fitz.Rect(corpo.x0 + larg / 2 - alt_q * 0.75, corpo.y1 - alt_q, corpo.x0 + larg / 2 + alt_q * 0.75, corpo.y1)
        _qtd(pg, q, it['qtd'], it['qtd'] > 1)
        return
    # vários produtos: faixa preta com o total e uma linha por produto, separadas
    mostrar = itens[:MAX_ITENS]
    faixa = fitz.Rect(corpo.x0, corpo.y0, corpo.x1, corpo.y0 + 15)
    pg.draw_rect(faixa, color=(0, 0, 0), fill=(0, 0, 0), width=0)
    tot = sum(i['qtd'] for i in itens)
    _texto_caixa(pg, faixa, '%d PRODUTOS DIFERENTES  ·  %d UNIDADES NO TOTAL' % (len(itens), tot), NEGRITO, 9, 5, (1, 1, 1), centro=True, max_linhas=1)
    resto = len(itens) - len(mostrar)
    base = corpo.y1 - (11 if resto else 0)
    h = (base - faixa.y1 - 2) / len(mostrar)
    y = faixa.y1 + 2
    for n, it in enumerate(mostrar, 1):
        r = fitz.Rect(corpo.x0, y, corpo.x1, y + h)
        if n > 1:
            pg.draw_line((r.x0, r.y0), (r.x1, r.y0), color=(0, 0, 0), width=1.2, dashes='[3 2] 0')
        bolinha = min(h - 6, 16)
        pg.draw_circle((r.x0 + bolinha / 2 + 1, r.y0 + h / 2), bolinha / 2, color=(0, 0, 0), width=1)
        _texto_caixa(pg, fitz.Rect(r.x0 + 1, r.y0 + h / 2 - bolinha / 2, r.x0 + bolinha + 1, r.y0 + h / 2 + bolinha / 2), str(n), NEGRITO, bolinha * 0.7, 5, centro=True, max_linhas=1)
        lq = min(h - 4, 46) * 1.25
        q = fitz.Rect(r.x1 - lq, r.y0 + 2, r.x1, r.y1 - 2)
        _qtd(pg, q, it['qtd'], it['qtd'] > 1)
        txt = fitz.Rect(r.x0 + bolinha + 5, r.y0 + 2, q.x0 - 4, r.y1 - 2)
        desc = ' · '.join(x for x in (it.get('variacao'), it.get('descricao')) if x)
        if desc and txt.height > 26:
            alt_desc = min(9, txt.height * 0.25)
            _texto_caixa(pg, fitz.Rect(txt.x0, txt.y0, txt.x1, txt.y1 - alt_desc - 1), it['sku'], NEGRITO, 30, 7, max_linhas=2, sku=True)
            _texto_caixa(pg, fitz.Rect(txt.x0, txt.y1 - alt_desc, txt.x1, txt.y1), desc, FONTE, alt_desc, 4, max_linhas=1)
        else:
            _texto_caixa(pg, txt, it['sku'], NEGRITO, 30, 6, max_linhas=2, sku=True)
        y += h
    if resto:
        _escreve(pg, corpo.x0, base, ['+ %d produto(s) - veja a etiqueta ao lado' % resto], NEGRITO, 8)


def _etiqueta_deitada(dst, src_doc, e, total, impresso=''):
    """Monta a etiqueta 150x100 (deitada) numa página do documento temporário."""
    pg = dst.new_page(width=LARG, height=ALT)
    for nome, arq in _ARQ_FONTES.items():
        pg.insert_font(fontname=nome, fontfile=_os.path.join(_PASTA_FONTES, arq))
    src = src_doc[e['pagina']]
    rec = _area_original(src)
    margem = 2 * MM
    alt_disp = ALT - 2 * margem
    esc = alt_disp / rec.height
    larg_orig = min(rec.width * esc, LARG * 0.52)
    destino = fitz.Rect(margem, margem, margem + larg_orig, ALT - margem)
    pg.show_pdf_page(destino, src_doc, e['pagina'], clip=rec, keep_proportion=True)
    corte = destino.x1 + 2 * MM
    pg.draw_line((corte, margem), (corte, ALT - margem), color=(0, 0, 0), width=1, dashes='[4 3] 0')
    _desenha_lado(pg, e, total, (corte + 2.5 * MM, margem + 1, LARG - margem - 1, ALT - margem - 1), impresso=impresso)
    return pg


# ---------------------------------------------------------------- etiqueta da manta geotêxtil (metragem)
LARGURAS_MANTA = (2.15, 2.30)            # larguras que a loja vende, em metros
MANTAS_POR_ETIQUETA = 2
_RE_MANTA = re.compile(r'^GEO_?(\d+(?:[.,]\d+)?)_(\d+(?:[.,]\d+)?)M2$', re.I)


def medidas_manta(sku):
    """'GEO2,15_170m2' (já sem disfarces) -> (2.15, 170.0). None se o SKU não seguir o padrão ou a largura não for uma
    das que a loja vende: melhor não sair etiqueta do que sair com a conta errada."""
    m = _RE_MANTA.match(sku or '')
    if not m:
        return None
    larg, m2 = (float(x.replace(',', '.')) for x in m.groups())
    return (larg, m2) if larg in LARGURAS_MANTA and m2 > 0 else None


def mantas_do_pedido(e):
    """(mantas, fora) da venda: mantas = [{larg, m2, qtd}] (a mesma medida em duas linhas é somada na quantidade);
    fora = SKUs que começam com GEO e não deu para entender. Com algum `fora`, a venda fica sem etiqueta da manta."""
    mantas, fora = {}, []
    for it in e.get('itens') or []:
        if not it['sku'].upper().startswith('GEO'):
            continue
        med = medidas_manta(it['sku'])
        if med:
            mantas[med] = mantas.get(med, 0) + it['qtd']
        else:
            fora.append(it['sku'])
    return ([] if fora else [{'larg': k[0], 'm2': k[1], 'qtd': q} for k, q in mantas.items()]), fora


def _num(v):
    s = ('%.2f' % v).replace('.', ',')
    if len(s) > 6:
        s = s[:-6] + '.' + s[-6:]
    return s[:-3] if s.endswith(',00') else s


def _linha(pg, x0, x1, y, texto, tam, fonte=NEGRITO, cor=(0, 0, 0), centro=True):
    """Uma linha só, com o topo em `y`; se não couber na largura, diminui a letra (nunca quebra nem some)."""
    tam = min(tam, (x1 - x0) / _larg(texto, fonte, 1))
    x = x0 + (x1 - x0 - _larg(texto, fonte, tam)) / 2 if centro else x0
    pg.insert_text((x, y + tam * 0.93), texto, fontname=fonte, fontsize=tam, color=cor)


def _etiqueta_manta(dst, e, mantas, n1, parte, partes, varias, impresso):
    """Etiqueta 100x150 em pé que vai junto com a manta: explica a conta m² ÷ largura = metros lineares. `mantas`: até 2.
    Layout aprovado pelo dono em 11/12/2026 (versão 10)."""
    branco, m = (1, 1, 1), 4 * MM
    pg = dst.new_page(width=ALT, height=LARG)
    for nome, arq in _ARQ_FONTES.items():
        pg.insert_font(fontname=nome, fontfile=_os.path.join(_PASTA_FONTES, arq))
    x0, x1, fundo = m, ALT - m, LARG - m
    a, b = x0 + 2 * MM, x1 - 2 * MM

    def caixa(y, alt, preto=False, borda=1.2):
        r = fitz.Rect(x0, y, x1, y + alt)
        pg.draw_rect(r, color=(0, 0, 0), fill=(0, 0, 0) if preto else None, width=borda)
        return r

    def textos(it):
        m2, larg, q, lin = _num(it['m2']), '%.2f' % it['larg'], it['qtd'], _num(it['m2'] / it['larg'])
        larg = larg.replace('.', ',')
        return {'comprou': '%s m²' % m2 if q == 1 else '%d × %s m²' % (q, m2), 'larg': larg + ' m', 'lin': lin + ' m',
                'conta': '%s m² ÷ %s m = %s m' % (m2, larg, lin),
                'frase': ('você comprou %s m de comprimento' if q == 1 else 'cada unidade: %s m de comprimento') % lin,
                'topo': 'COMPRIMENTO (LINEAR)' if q == 1 else 'KIT %d UNIDADES · CADA UMA COM' % q,
                'prova': '%s %s m × %s m = %s m²' % ('total linear =' if q == 1 else 'cada uma:', lin, larg, m2)}

    r = caixa(m, 15 * MM, preto=True)
    _linha(pg, a, b, r.y0 + 0.8 * MM, '⚠ ATENÇÃO ⚠', 27, cor=branco)
    y = r.y1 + 2 * MM
    if not varias:
        t = textos(mantas[0])
        r = caixa(y, 18 * MM)
        _linha(pg, x0 + 3 * MM, b, r.y0 + 2 * MM, 'Você comprou:  ' + t['comprou'], 13, centro=False)
        _linha(pg, x0 + 3 * MM, b, r.y0 + 9.5 * MM, 'Largura escolhida:  ' + t['larg'], 13, centro=False)
        r = caixa(r.y1 + 2 * MM, 28 * MM)
        _linha(pg, a, b, r.y0 + 1.5 * MM, 'A CONTA', 9, FONTE)
        _linha(pg, a, b, r.y0 + 6 * MM, t['conta'], 15)
        _linha(pg, a, b, r.y0 + 14.5 * MM, 'O resultado é o metro linear, ou seja:', 9, FONTE)
        _linha(pg, a, b, r.y0 + 19.5 * MM, t['frase'], 11)
        r = caixa(r.y1 + 2 * MM, 27 * MM, preto=True)
        _linha(pg, a, b, r.y0 + 2 * MM, t['topo'], 9.5, cor=branco)
        _linha(pg, a, b, r.y0 + 7 * MM, t['lin'], 34, cor=branco)
        _linha(pg, a, b, r.y0 + 20.5 * MM, t['prova'], 10, cor=branco)
        y, alt_aviso, tam_aviso = r.y1 + 2 * MM, 28 * MM, 10.5
    else:
        alt_aviso, tam_aviso = 22 * MM, 9.5
        y_aviso = fundo - 17 * MM - alt_aviso - 2 * MM
        alt = (y_aviso - y) / MANTAS_POR_ETIQUETA - 2 * MM
        for n, it in enumerate(mantas, n1):
            t = textos(it)
            r = caixa(y, alt, borda=1.6)
            _linha(pg, a, b, r.y0 + 1.5 * MM, 'MANTA %d:  %s  ·  largura %s' % (n, t['comprou'], t['larg']), 10.5)
            _linha(pg, a, b, r.y0 + 7 * MM, 'A conta:  ' + t['conta'], 11)
            f = fitz.Rect(r.x0 + 1.5 * MM, r.y0 + 12.5 * MM, r.x1 - 1.5 * MM, r.y1 - 1.5 * MM)
            pg.draw_rect(f, color=(0, 0, 0), fill=(0, 0, 0))
            _linha(pg, a, b, f.y0 + 2 * MM, t['topo'], 8, cor=branco)
            _linha(pg, a, b, f.y0 + 6.5 * MM, t['lin'], 28, cor=branco)
            _linha(pg, a, b, f.y1 - 6 * MM, t['prova'], 8.5, cor=branco)
            y = r.y1 + 2 * MM
        y = y_aviso                      # a última etiqueta pode ter uma manta só: o aviso continua no mesmo lugar
    r = caixa(y, alt_aviso, borda=3)
    _linha(pg, a, b, r.y0 + 2 * MM, 'ANTES DE ABRIR RECLAMAÇÃO:', 12)
    aviso = 'meça o comprimento com uma trena e tire fotos desta etiqueta, do produto e da embalagem.'
    for k, ln in enumerate(_quebra(aviso, NEGRITO, tam_aviso, r.width - 6 * MM)):
        _linha(pg, x0 + 3 * MM, x1 - 3 * MM, r.y0 + 8.5 * MM + k * tam_aviso * 1.16, ln, tam_aviso)
    r = caixa(r.y1 + 2 * MM, fundo - r.y1 - 2 * MM)
    meio = r.x0 + r.width * 0.64
    pg.draw_line((meio, r.y0), (meio, r.y1), color=(0, 0, 0), width=1.2)
    rotulo, numero = next(((k, v) for k, v in (('PEDIDO', e.get('pedido')), ('ENVIO', e.get('envio')), ('PEDIDO', e.get('upseller'))) if v), ('PEDIDO', '—'))
    _linha(pg, r.x0 + 4, meio - 4, r.y0 + 1.5 * MM, rotulo + (' · ETIQUETA %d/%d' % (parte, partes) if partes > 1 else ''), 8, FONTE)
    _linha(pg, r.x0 + 4, meio - 4, r.y0 + 6 * MM, numero, 12)
    _linha(pg, meio + 4, r.x1 - 4, r.y0 + 1.5 * MM, 'DATA DE ENVIO', 8, FONTE)
    _linha(pg, meio + 4, r.x1 - 4, r.y0 + 6 * MM, (impresso or '').split(' ')[0] or '—', 12)


def _etiquetas_manta(dst, e, impresso=''):
    """Etiqueta(s) da manta da venda (nenhuma se não houver manta); mais de 2 medidas continuam em outra, "ETIQUETA 1/2"."""
    mantas, _ = mantas_do_pedido(e)
    blocos = [mantas[i:i + MANTAS_POR_ETIQUETA] for i in range(0, len(mantas), MANTAS_POR_ETIQUETA)]
    for k, bloco in enumerate(blocos):
        _etiqueta_manta(dst, e, bloco, k * MANTAS_POR_ETIQUETA + 1, k + 1, len(blocos), len(mantas) > 1, impresso)


def _finaliza(deitadas, em_pe=True):
    """Gira as etiquetas montadas deitadas para a página em pé 100x150 (como a impressora térmica imprime). A etiqueta da
    manta já é montada em pé: só gira se o pedido for PDF deitado."""
    saida = fitz.open()
    try:
        try:
            deitadas.subset_fonts()       # só as letras usadas (o PDF fica bem menor); sem o fontTools, segue com a fonte inteira
        except Exception:
            pass
        for i in range(deitadas.page_count):
            ja_em_pe = deitadas[i].rect.height > deitadas[i].rect.width
            if em_pe:
                pg = saida.new_page(width=ALT, height=LARG)
                pg.show_pdf_page(pg.rect, deitadas, i, rotate=0 if ja_em_pe else -90)
            else:
                pg = saida.new_page(width=LARG, height=ALT)
                pg.show_pdf_page(pg.rect, deitadas, i, rotate=90 if ja_em_pe else 0)
        return saida.tobytes(garbage=3, deflate=True)
    finally:
        saida.close()


def gerar(dados, etqs, em_pe=True, impresso=''):
    """PDF novo com as etiquetas na ordem de `etqs` (cada uma com `pagina` do PDF original). `impresso` = "dd/mm/aaaa hh:mm"."""
    src = abrir(dados)
    deitadas = fitz.open()
    try:
        total = len(etqs)
        for e in etqs:
            if not isinstance(e.get('pagina'), int) or not 0 <= e['pagina'] < src.page_count:
                raise PdfInvalido('A lista de etiquetas não bate com o PDF. Anexe o arquivo de novo.')
            _etiqueta_deitada(deitadas, src, e, total, impresso)
            _etiquetas_manta(deitadas, e, impresso)          # logo depois da etiqueta do pedido
        return _finaliza(deitadas, em_pe)
    finally:
        src.close()
        deitadas.close()


VIAS_CONFERENCIA = ('DENTRO', 'FORA')    # via 1 vai dentro da embalagem, via 2 fora
PEQ_L, PEQ_A = 60 * MM, 40 * MM          # etiqueta pequena 60x40 mm, deitada (era 40x40 até 23/12/2026)
PEQ_ITENS = 3                            # produtos por etiqueta pequena (mais que isso continua numa 2ª, "parte 2/2")


def _desenha_pequena(pg, e, total, via, itens, parte, partes, impresso):
    """Etiqueta 60x40 (deitada) de conferência de devolução: só SKU e quantidade, o maior possível; em letra miúda o nº
    da sequência, a conta, dentro/fora, o pedido e a data/hora da impressão."""
    m = 1.5 * MM
    x0, y0, x1, y1 = m, m, PEQ_L - m, PEQ_A - m
    larg = x1 - x0
    # cabeçalho: Nº x/N (+ parte)   ML19   DENTRO
    seq = 'Nº %d/%d' % (e.get('seq', 0), total) + (' (%d/%d)' % (parte, partes) if partes > 1 else '')
    pg.insert_text((x0, y0 + 6), seq, fontname=NEGRITO, fontsize=6.5)
    onde = VIAS_CONFERENCIA[via - 1]
    tw = _larg(onde, NEGRITO, 6.5)
    pg.draw_rect(fitz.Rect(x1 - tw - 3, y0, x1, y0 + 7.8), color=(0, 0, 0), fill=(0, 0, 0), width=0)
    pg.insert_text((x1 - tw - 1.5, y0 + 6.2), onde, fontname=NEGRITO, fontsize=6.5, color=(1, 1, 1))
    conta = e.get('conta') or ({'ML': 'ML'}.get(e.get('plataforma'), '') or '?')
    x_conta = x0 + _larg(seq, NEGRITO, 6.5) + 3
    _texto_caixa(pg, fitz.Rect(x_conta, y0, x1 - tw - 5, y0 + 8), conta, NEGRITO, 6.5, 4, max_linhas=1)
    # rodapé: pedido · impresso
    ped = e.get('pedido') or (('Envio ' + e['envio']) if e.get('envio') else '')
    rod = ' · '.join(x for x in (('Pedido ' + ped) if ped and not ped.startswith('Envio') else ped, impresso) if x)
    if rod:
        _texto_caixa(pg, fitz.Rect(x0, y1 - 6.5, x1, y1), texto_legivel(rod), FONTE, 5.5, 3.5, centro=True, max_linhas=1)
    pg.draw_line((x0, y0 + 9), (x1, y0 + 9), color=(0, 0, 0), width=0.6)
    pg.draw_line((x0, y1 - 7.5), (x1, y1 - 7.5), color=(0, 0, 0), width=0.6)
    corpo = fitz.Rect(x0, y0 + 10.5, x1, y1 - 9)
    if not itens:
        _texto_caixa(pg, corpo, 'SKU NÃO VEIO NA ETIQUETA DO UPSELLER', NEGRITO, 16, 5, centro=True, max_linhas=4)
        return
    if len(itens) == 1:          # SKU à esquerda, o maior possível; quantidade numa caixa à direita
        it = itens[0]
        lq = min(corpo.height, larg * 0.3)
        q = fitz.Rect(corpo.x1 - lq, corpo.y0 + (corpo.height - lq) / 2, corpo.x1, corpo.y0 + (corpo.height + lq) / 2)
        _texto_caixa(pg, fitz.Rect(corpo.x0, corpo.y0, q.x0 - 3, corpo.y1), it['sku'], NEGRITO, 40, 5, centro=True, max_linhas=3, sku=True)
        _qtd(pg, q, it['qtd'], it['qtd'] > 1)
        return
    h = corpo.height / len(itens)
    for n, it in enumerate(itens):
        r = fitz.Rect(corpo.x0, corpo.y0 + n * h, corpo.x1, corpo.y0 + (n + 1) * h)
        if n:
            pg.draw_line((r.x0, r.y0), (r.x1, r.y0), color=(0, 0, 0), width=0.8, dashes='[2 1.5] 0')
        lq = min(h - 2, 30) * 1.4
        q = fitz.Rect(r.x1 - lq, r.y0 + 1, r.x1, r.y1 - 1)
        _qtd(pg, q, it['qtd'], it['qtd'] > 1)
        _texto_caixa(pg, fitz.Rect(r.x0, r.y0 + 1, q.x0 - 2, r.y1 - 1), it['sku'], NEGRITO, 22, 4, max_linhas=2, sku=True)


def gerar_pequena(etqs, impresso=''):
    """PDF de etiquetas 60x40 mm (deitadas) para conferir devoluções: 2 por venda (DENTRO e FORA da embalagem), na mesma ordem
    e numeração "Nº x/N" da etiqueta grande, só SKU e quantidade. Venda com mais de 3 produtos continua em outra
    etiqueta ("parte 2/2"), também em 2 vias."""
    doc = fitz.open()
    try:
        total = len(etqs)
        for e in etqs:
            itens = e.get('itens') or []
            blocos = [itens[i:i + PEQ_ITENS] for i in range(0, len(itens), PEQ_ITENS)] or [[]]
            for parte, bloco in enumerate(blocos, 1):
                for via in (1, 2):
                    pg = doc.new_page(width=PEQ_L, height=PEQ_A)
                    for nome, arq in _ARQ_FONTES.items():
                        pg.insert_font(fontname=nome, fontfile=_os.path.join(_PASTA_FONTES, arq))
                    _desenha_pequena(pg, e, total, via, bloco, parte, len(blocos), impresso)
        try:
            doc.subset_fonts()
        except Exception:
            pass
        return doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()


# ---------------------------------------------------------------- Mercado Livre (somente leitura)
_RE_NUM = re.compile(r'^\d{8,15}$')


def _get(tk, caminho):
    """GET sem insistir em 403/404 (o envio é de outra conta); tenta de novo só em 429/5xx."""
    for tentativa in range(2):
        try:
            r = fontes._SESS.get(fontes.API + caminho, headers={'Authorization': 'Bearer ' + tk}, timeout=(5, 15))
        except Exception:
            if tentativa:
                return None, 'sem conexão'
            continue
        if r.status_code in (429, 500, 502, 503, 504) and not tentativa:
            continue
        if r.status_code != 200:
            return None, 'HTTP %s' % r.status_code
        try:
            return r.json(), ''
        except ValueError:
            return None, 'resposta inválida'
    return None, 'sem resposta'


def _pedido_do_envio(tk, envio, sh):
    """Id do pedido do envio: `order_id` do envio; se não vier, os itens do envio (`/shipments/{id}/items`)."""
    ped = sh.get('order_id') if isinstance(sh, dict) else None
    if ped:
        return str(ped)
    itens, _ = _get(tk, '/shipments/%s/items' % envio)
    for it in itens if isinstance(itens, list) else []:
        if isinstance(it, dict) and it.get('order_id'):
            return str(it['order_id'])
    return ''


_PEDIDO_CANCELADO = ('cancelled', 'invalid', 'pending_cancel')


def _situacao_envio(tk, envio, sh, ped, od):
    """'cancelada', 'ok' ou '' (não deu para saber). Cancelada = o envio foi cancelado ou nenhum pedido DESTE envio continua de pé;
    carrinho com só uma parte cancelada continua 'ok'. `od` = o pedido `ped`, já lido."""
    if str(sh.get('status') or '').lower() in ('cancelled', 'canceled'):
        return 'cancelada'

    def deste(o):
        """True = pedido de pé neste envio; False = cancelado; None = foi para outro envio."""
        if str(o['status']).lower() in _PEDIDO_CANCELADO:
            return False
        outro = str((o.get('shipping') or {}).get('id') or '')
        return None if outro and outro != str(envio) else True
    if not sh.get('status') or not isinstance(od, dict) or not od.get('status'):
        return ''
    vistos = [deste(od)]
    if vistos[0]:
        return 'ok'
    itens, _ = _get(tk, '/shipments/%s/items' % envio)
    if not isinstance(itens, list):
        return ''
    for oid in sorted({str(i['order_id']) for i in itens if isinstance(i, dict) and i.get('order_id')} - {ped}):
        o, _ = _get(tk, '/orders/%s' % oid)
        if not isinstance(o, dict) or not o.get('status'):
            return ''
        vistos.append(deste(o))
        if vistos[-1]:
            return 'ok'
    return 'cancelada' if False in vistos else ''


def info_envio_ml(envio, tokens, conta_provavel=''):
    """{envio, conta, pedido, venda, coleta_dt, situacao, erro}: acha de qual conta é o envio (só a dona lê) e o nº da venda
    (carrinho/pack_id quando houver, que é o nº que o ML mostra em Vendas; senão o id do pedido).
    `tokens` = {conta: token}; a conta lida na etiqueta (`conta_provavel`) é tentada primeiro."""
    saida = {'envio': envio, 'conta': '', 'pedido': '', 'venda': '', 'coleta_dt': '', 'situacao': '', 'erro': '', 'itens': []}
    if not _RE_NUM.match(str(envio or '')):
        saida['erro'] = 'nº de envio inválido'
        return saida
    ordem = sorted(tokens.items(), key=lambda kv: kv[0] != conta_provavel)
    for conta, tk in ordem:
        sh, erro = _get(tk, '/shipments/%s' % envio)
        if not isinstance(sh, dict):
            saida['erro'] = erro
            continue
        saida['conta'] = conta
        saida['erro'] = ''
        lim = ((sh.get('lead_time') or {}).get('estimated_handling_limit') or {}).get('date') or ''
        if re.match(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', str(lim)):
            saida['coleta_dt'] = str(lim)[:16]
        ped = _pedido_do_envio(tk, envio, sh)
        if ped:
            saida['pedido'] = ped
            od, _ = _get(tk, '/orders/%s' % ped)
            saida['venda'] = str((od or {}).get('pack_id') or ped)
            saida['itens'] = itens_do_pedido_ml(od)
            saida['situacao'] = _situacao_envio(tk, envio, sh, ped, od)
        else:
            saida['situacao'] = 'cancelada' if str(sh.get('status') or '').lower() in ('cancelled', 'canceled') else ''
            saida['erro'] = 'o Mercado Livre não informou o pedido deste envio'
        return saida
    saida['erro'] = 'não consegui ler o envio no Mercado Livre (%s)' % (saida['erro'] or 'sem resposta')
    return saida


def itens_do_pedido_ml(od):
    """Produto do pedido do ML com o SKU que o ML guardou na venda (`seller_sku`; se não vier, o `seller_custom_field`). Só devolve
    quando o pedido tem UM produto: é para completar a etiqueta que o UpSeller imprimiu sem SKU (30/12/2026); pedido com vários
    produtos não é usado, para nunca juntar o produto errado."""
    itens = (od or {}).get('order_items') if isinstance(od, dict) else None
    if not isinstance(itens, list) or len(itens) != 1 or not isinstance(itens[0], dict):
        return []
    it = itens[0]
    item = it.get('item') if isinstance(it.get('item'), dict) else {}
    sku = str(item.get('seller_sku') or item.get('seller_custom_field') or '').strip()[:100]
    q = it.get('quantity')
    if not sku or isinstance(q, bool) or not isinstance(q, int) or not 1 <= q <= 9999:
        return []
    var = ', '.join(str(a.get('value_name') or '') for a in (item.get('variation_attributes') or []) if isinstance(a, dict))
    return [{'sku': sku, 'qtd': q, 'variacao': var[:120], 'descricao': str(item.get('title') or '')[:200]}]


def _completar_sku_ml(e, lista):
    """Etiqueta do ML que veio do UpSeller sem produto, ou com o produto sem SKU: usa o do pedido no ML. Só quando é UM produto
    e a quantidade da etiqueta confere com a do pedido. Devolve True se completou."""
    novos = _itens_extras(lista)
    if len(novos) != 1:
        return False
    atuais = e.get('itens') or []
    if atuais and not (len(atuais) == 1 and not str(atuais[0].get('sku_original') or '').strip() and atuais[0].get('qtd') == novos[0]['qtd']):
        return False
    if atuais:
        novos[0]['variacao'] = atuais[0].get('variacao') or novos[0]['variacao']
        novos[0]['descricao'] = atuais[0].get('descricao') or novos[0]['descricao']
    e.update(itens=novos, total_itens=novos[0]['qtd'], grupo=_grupo_dos_itens(novos), lido=True, sku_do_ml=True)
    return True


# ---------------------------------------------------------------- junta o que a tela mandou
_DIAS = ('seg', 'ter', 'qua', 'qui', 'sex', 'sáb', 'dom')
_RE_HORA = re.compile(r'^([01]?\d|2[0-3]):([0-5]\d)$')


def texto_coleta(coleta_dt, hora=''):
    """'2026-11-28T14:00' (+ hora fixa da coleta, se a equipe informou) -> 'sáb 28/11 14:00'."""
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?', str(coleta_dt or ''))
    if not m:
        return ''
    import datetime as _dt
    try:
        d = _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return ''
    h = hora if _RE_HORA.match(hora or '') else ('%s:%s' % (m.group(4), m.group(5)) if m.group(4) else '')
    return ('%s %02d/%02d %s' % (_DIAS[d.weekday()], d.day, d.month, h)).strip()


_RE_LIVRE = re.compile(r'^[0-9A-Za-z ]{0,30}$')


def _itens_extras(lista):
    """Produtos que a tela buscou na Shopee -> itens da etiqueta. Se algum estiver fora do formato, não usa nenhum
    (melhor "SKU não veio" do que uma etiqueta com produto faltando)."""
    saida = []
    for x in lista if isinstance(lista, list) and len(lista) <= 100 else []:
        q = x.get('qtd') if isinstance(x, dict) else None
        if isinstance(q, bool) or not isinstance(q, int) or not 1 <= q <= 9999:
            return []
        sku = str(x.get('sku') or '').strip()[:100]
        saida.append({'sku_original': sku, 'sku': sku_legivel(sku) or '(sem SKU)', 'variacao': texto_legivel(str(x.get('variacao') or '')[:120]),
                      'descricao': texto_legivel(str(x.get('descricao') or '')[:200]), 'qtd': q})
    return saida


def aplicar_extras(etqs, extras, hora=''):
    """Junta às etiquetas lidas do PDF o que a tela achou no Mercado Livre (conta, nº da venda, prazo) e na Shopee (produtos
    e prazo). `extras` é {pagina: {conta, pedido, coleta_dt, itens}}; valores fora do formato são ignorados (o PDF manda, a
    tela só complementa). Como o SKU pode chegar aqui, devolve a lista reordenada e renumerada."""
    for e in etqs:
        x = extras.get(str(e['pagina'])) or extras.get(e['pagina']) or {}
        if not isinstance(x, dict):
            continue
        conta = str(x.get('conta') or '')
        if conta in fontes.CONTAS and e.get('plataforma') in ('ML', ''):
            e['conta'] = conta
            e['plataforma'] = 'ML'
        ped = str(x.get('pedido') or '')
        if ped and re.match(r'^\d{6,20}$', ped) and not e.get('pedido'):
            e['pedido'] = ped
        if e.get('plataforma') == 'SHOPEE' and not e.get('itens'):
            itens = _itens_extras(x.get('itens'))
            if itens:
                e.update(itens=itens, total_itens=sum(i['qtd'] for i in itens), grupo=_grupo_dos_itens(itens), lido=True)
        if e.get('plataforma') == 'ML' and x.get('itens'):
            _completar_sku_ml(e, x.get('itens'))
        col = texto_coleta(x.get('coleta_dt'), hora)
        if col:
            e['coleta'] = col
        elif hora and _RE_HORA.match(hora) and e.get('despachar'):
            e['coleta'] = e['despachar'] + ' ' + hora
    return ordenar(etqs)
