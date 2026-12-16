"""Regras da aba Etiquetas Elisson: o que prova que a etiqueta é dele, o SKU que pode sair e a loja que vai para a planilha.

Padrão conferido em 478 vendas (08/09 a 08/12/2026) e no PDF real de 10/12/2026:
- nº do UpSeller da conta dele sempre começa com UP2REA (a nossa conta é UP51AX);
- Mercado Livre: remetente "VOA Commerce #2205189699"; Shopee: nota fiscal do CNPJ 58.783.900/0001-32;
- a Declaração de Conteúdo traz o nome da loja como está no UpSeller (VOA Commerce ML, EVOA Shopmix, VOA Commerce Shop);
- o que a Mogilar embala e cobra dele são as mantas DROP_BP50_<m²>m2 e DROP_VP50_<m²>m2;
- regra do dono (16/12/2026): todo SKU dele tem DROP. Tem DROP, a etiqueta sai e vai para a planilha; sem DROP, para.
Só lê texto: nada aqui fala com o Mercado Livre, a Shopee ou a planilha."""
import re
import unicodedata

PREFIXO_UPSELLER = 'UP2REA'
VENDEDORES = {'2205189699': 'VOA Commerce ML'}
CNPJ = '58783900000132'
LOJAS = {'VOACOMMERCEML': 'VOA Commerce ML', 'VOACOMMERCE': 'VOA Commerce ML', 'EVOASHOPMIX': 'EVOA Shopmix',
         'VOACOMMERCESHOP': 'VOA Commerce Shop'}
NOSSOS_VENDEDORES = {'1259113738', '201547462'}      # ML44 e ML19
NOSSOS_CNPJ = {'44980935000157'}

MEDIDAS = (5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 150, 200)
SKUS = ['DROP_%s_%dm2' % (p, m) for p in ('BP50', 'VP50') for m in MEDIDAS if (p, m) != ('VP50', 70)]   # cadastrados no Bling
MAX_NOME_LOJA = 20                                   # tamanho da coluna Conta no Apps Script

_RE_UP = re.compile(r'\b(UP\d[0-9A-Z]{3})\d{6}\b')
_RE_VENDEDOR = re.compile(r'^\s*(.{3,80}?)\s*#(\d{6,12})\s*$', re.M)
_RE_CHAVE_NF = re.compile(r'\b\d{44}\b')
_RE_RASTREIO = re.compile(r'\bBR\d{12}[0-9A-Z]\b')
_RE_REMETENTE = re.compile(r'REMETENTE\s*\n\s*NOME:\s*([^\n]+)', re.I)
_RE_VOA = re.compile(r'^\s*(?:E[\s-]?)?VOA\b', re.I)      # VOA Commerce, EVOA Shopmix, E-VOA… (loja nova dele também)
_RE_SKU = re.compile(r'^DROP[_ -]*(BP|VP)[_ -]*50(?:-1,5)?[_ -]*0*(\d{1,3})\s*(M2)?$', re.I)


def _letras(t):
    t = unicodedata.normalize('NFKD', t or '')
    return re.sub(r'[^A-Z0-9]', '', ''.join(c for c in t if not unicodedata.combining(c)).upper())


def sinais(texto):
    """O que o texto da página diz sobre o dono: prefixos do UpSeller, vendedor do ML, CNPJ da nota, loja e rastreio."""
    texto = texto or ''
    lojas = [LOJAS[k] for k in (_letras(x) for x in texto.splitlines()) if k in LOJAS]
    rem = _RE_REMETENTE.search(texto)
    r = _RE_RASTREIO.search(texto)
    return {'up': sorted(set(_RE_UP.findall(texto))), 'vendedores': [[n.strip(), i] for n, i in _RE_VENDEDOR.findall(texto)],
            'cnpj': sorted({k[6:20] for k in _RE_CHAVE_NF.findall(texto) if k[20:22] == '55'}), 'lojas': lojas,
            'remetente': rem.group(1).strip()[:80] if rem else '', 'rastreio': r.group(0) if r else ''}


def juntar_sinais(a, b):
    """Sinais da etiqueta `a` com os da Declaração de Conteúdo `b` do mesmo pedido."""
    saida = {k: list(a.get(k) or []) + [x for x in b.get(k) or [] if x not in (a.get(k) or [])] for k in ('up', 'vendedores', 'cnpj', 'lojas')}
    for k in ('remetente', 'rastreio'):
        saida[k] = a.get(k) or b.get(k) or ''
    return saida


def loja_voa(s):
    """True se quem ENVIA é uma loja VOA/EVOA (remetente da declaração ou vendedor do ML). Não olha o resto da etiqueta:
    um comprador ou endereço com "Voa" não prova nada."""
    return any(_RE_VOA.match(n or '') for n in [s.get('remetente')] + [n for n, _ in s.get('vendedores') or []])


def por_que_nao_e_dele(s):
    """'' quando é certo que a etiqueta é do Elisson; senão o motivo, em palavras simples. Um sinal de outra conta
    derruba a etiqueta mesmo que haja outro a favor: na dúvida, não entra."""
    s = s or {}
    outros = [u for u in s.get('up') or [] if u != PREFIXO_UPSELLER]
    if outros:
        return 'é de outra conta do UpSeller (%s…; as do Elisson começam com %s)' % (outros[0], PREFIXO_UPSELLER)
    nosso = next((n for n, i in s.get('vendedores') or [] if i in NOSSOS_VENDEDORES), '')
    if nosso:
        return 'o remetente é a nossa loja (%s)' % nosso
    if set(s.get('cnpj') or []) & NOSSOS_CNPJ:
        return 'a nota fiscal é da nossa empresa'
    if (PREFIXO_UPSELLER in (s.get('up') or []) or any(i in VENDEDORES for _, i in s.get('vendedores') or [])
            or CNPJ in (s.get('cnpj') or []) or s.get('lojas') or loja_voa(s)):
        return ''
    return 'não traz nada que prove que é do Elisson (nº %s, loja VOA/EVOA ou a nota fiscal dele)' % PREFIXO_UPSELLER


def e_dele(etq):
    return not por_que_nao_e_dele(etq.get('sinais'))


def loja(etq):
    """Nome da loja do Elisson como está no UpSeller (vai para a coluna Conta da planilha)."""
    s = etq.get('sinais') or {}
    rem = _letras(s.get('remetente'))
    if rem in LOJAS:
        return LOJAS[rem]
    for _, i in s.get('vendedores') or []:
        if i in VENDEDORES:
            return VENDEDORES[i]
    if s.get('lojas'):
        return s['lojas'][0]
    if s.get('remetente'):                           # loja nova na conta dele: vale o nome impresso
        return s['remetente'][:MAX_NOME_LOJA]
    if s.get('vendedores'):
        return s['vendedores'][0][0][:MAX_NOME_LOJA]
    return 'Elisson ' + ({'ML': 'ML', 'SHOPEE': 'Shopee', 'TIKTOK': 'TikTok'}.get(etq.get('plataforma')) or '(sem loja)')


def sku_certo(sku):
    """'DROP_BP50 80 m2', 'DROP-BP50-80m2' ou 'DROP_BP50_80' -> 'DROP_BP50_80m2'. Outro SKU com DROP fica como veio;
    '' sem a palavra DROP (a etiqueta não sai). Recebe o SKU já legível."""
    sku = ' '.join(str(sku or '').split())
    m = _RE_SKU.match(sku)
    if m and int(m.group(2)):
        certo = 'DROP_%s50_%dm2' % (m.group(1).upper(), int(m.group(2)))
        if m.group(3) or certo in SKUS:              # sem o "m2", só vale medida que existe no cadastro
            return certo
    return sku if 'DROP' in sku.upper() else ''


def falta_sku(etq):
    """'' se a etiqueta pode sair; senão o que está errado com o SKU."""
    itens = etq.get('itens') or []
    if not itens:
        if not etq.get('tem_declaracao'):
            return 'este PDF veio sem a Declaração de Conteúdo, que é onde está o SKU. No UpSeller, imprima de novo a etiqueta com a declaração'
        return 'a Declaração de Conteúdo veio, mas não deu para ler o SKU ou a quantidade'
    fora = [i['sku'] for i in itens if not sku_certo(i.get('sku'))]
    return 'SKU sem a palavra DROP: ' + ', '.join(fora[:4]) if fora else ''


def sku_manual(valor):
    """Confere o preenchimento manual da tela: {itens: [{sku, qtd}], quem}. Devolve (itens, quem) ou (None, '')."""
    if not isinstance(valor, dict):
        return None, ''
    quem = ' '.join(str(valor.get('quem') or '').split())[:60]
    lista = valor.get('itens')
    if len(quem) < 2 or not isinstance(lista, list) or not 1 <= len(lista) <= 8:
        return None, ''
    itens = []
    for x in lista:
        sku, q = (x.get('sku'), x.get('qtd')) if isinstance(x, dict) else ('', 0)
        if sku not in SKUS or isinstance(q, bool) or not isinstance(q, int) or not 1 <= q <= 999:
            return None, ''
        itens.append({'sku_original': sku, 'sku': sku, 'variacao': '', 'descricao': '', 'qtd': q})
    return itens, quem


def preparar(etqs, manuais=None):
    """Aplica as regras às etiquetas lidas. Devolve (etiquetas, de_fora, copias):
    - de_fora = [{pagina, motivo}] das que não são dele (com alguma, o arquivo inteiro é recusado pela rota);
    - copias = páginas com a mesma etiqueta de outra página do arquivo (só a primeira fica).
    Cada etiqueta que fica ganha `conta` = loja dele e, se o SKU não pode sair, `falta_sku`. O SKU manual só vale onde falta."""
    manuais = manuais or {}
    boas, de_fora, copias, vistas = [], [], [], set()
    for e in sorted(etqs, key=lambda x: x['pagina']):
        motivo = por_que_nao_e_dele(e.get('sinais'))
        rastreio = (e.get('sinais') or {}).get('rastreio') or ''
        if not e.get('envio') and rastreio:
            e['envio'] = rastreio
        chave = e.get('envio') or e.get('upseller') or e.get('pedido')
        if not motivo and not chave:
            motivo = 'não tem nº de pedido, de envio nem do UpSeller'
        if motivo:
            de_fora.append({'pagina': e['pagina'], 'motivo': motivo})
            continue
        if chave in vistas:
            copias.append(e['pagina'])
            continue
        vistas.add(chave)
        e['conta'] = loja(e)
        e['falta_sku'] = falta_sku(e)
        if e['falta_sku']:
            itens, quem = sku_manual(manuais.get(str(e['pagina'])))
            if itens:
                e.update(itens=itens, total_itens=sum(i['qtd'] for i in itens), grupo='DROP', lido=True, falta_sku='', sku_manual=quem)
        else:
            for i in e['itens']:
                i['sku'] = sku_certo(i['sku'])
        boas.append(e)
    return boas, de_fora, copias


def quantidade(etq):
    """Coluna Quantidade da planilha: soma das unidades da etiqueta (vazio quando não há item)."""
    total = 0
    for x in etq.get('itens') or []:
        try:
            total += int(x.get('qtd') or 0)
        except (TypeError, ValueError):
            pass
    return total or ''


def texto_skus(etq):
    """Coluna SKUs da planilha; quando foi digitado, diz por quem."""
    t = ', '.join('%s x%s' % (x['sku'], x['qtd']) for x in etq.get('itens') or [])
    return (t + (' [SKU manual: %s]' % etq['sku_manual'] if etq.get('sku_manual') else ''))[:300]
