"use strict";
const $ = id => document.getElementById(id);
const el = (tag, props, ...filhos) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) { if (k === 'class') e.className = v; else e[k] = v; }
  for (const f of filhos) if (f !== null && f !== undefined) e.append(f instanceof Node ? f : String(f));
  return e;
};
const num = v => (v === null || v === undefined) ? '—' : Number(v).toLocaleString('pt-BR');
const brl = v => (v === null || v === undefined) ? '—' : Number(v).toLocaleString('pt-BR', {style:'currency', currency:'BRL'});
const pct = v => (v === null || v === undefined) ? '—' : Number(v).toLocaleString('pt-BR', {minimumFractionDigits: 1, maximumFractionDigits: 1}) + '%';
const ROT = {prejuizo: 'Prejuízo', abaixo: 'Abaixo da margem', dentro: 'Dentro da margem', sem_dados: 'Sem dados'};
const ENV = {a_enviar: 'A enviar', enviado: 'Já enviado', full: 'Full'};
const CONFIRMACAO = 'APLICAR_PRECO_VENDAS';

const DIRETO = $('vDivCfg').dataset.direto === '1';     // aba Vendas Mercado Livre: mesma tela, sem UpSeller e sem Shopee
const NOME_LISTA = {atrasadas: 'Envios de hoje: Atrasadas. Enviar', hoje: 'Envios de hoje (atrasadas e as que vencem hoje)', proximos: 'Próximos dias'};
const travarBusca = v => { for (const b of document.querySelectorAll('[data-busca]')) b.disabled = v; };

let RAW = [], CAD = {}, LINHAS = [], SEL = new Set(), OVR = {}, INFO = {}, PEND = new Set(), IMPOSTOS = {}, RES = {};
let PERIODO = '', DIA = '', VERSAO = 0;
let MODO_ENVIAR = false, aba = 'mogilar', sub = 'a_enviar', busca = '';
const CLASSES = new Set(), UPF = new Set();     // filtros que podem ser ligados juntos: situação (vazio = todas) e UpSeller (vazio = os dois); entre os grupos vale "e", dentro do grupo "ou"

function mensagem(texto, tipo){ const m = $('vMsg'); m.textContent = texto || ''; m.hidden = !texto; m.className = 'aviso' + (tipo ? ' ' + tipo : ''); }
function progresso(texto, p){
  $('vProg').hidden = texto === null; if (texto === null) return;
  $('vBarra').style.width = Math.max(2, Math.min(100, p || 0)) + '%'; $('vTxt').textContent = texto;
}
async function json(url, corpo){
  const r = await fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(corpo)});
  if (r.status === 401) { location.href = '/login'; throw new Error('Sessão expirada'); }
  let d = null; try { d = await r.json(); } catch(e) {}
  if (!r.ok || !d || d.ok === false) throw new Error((d && d.error) || ('Erro ' + r.status + '. O servidor pode estar acordando; tente de novo em 1 minuto.'));
  return d;
}
async function comTentativas(fn, n = 3){
  let ultimo;
  for (let i = 0; i < n; i++) { try { return await fn(); } catch (e) { ultimo = e; if (/Sessão expirada/.test(e.message)) throw e; await new Promise(r => setTimeout(r, 1200 * (i + 1))); } }
  throw ultimo;
}
const parametros = () => ({imposto_pct: $('vImposto').value, margem_padrao: $('vMargem').value, impostos: IMPOSTOS});
const chaveSku = r => r.sku || r.mlb;

// ---------- busca ----------
const DIAS_A_ENVIAR = 30;   // o UpSeller não tem filtro de data; o Mercado Livre só deixa ler até 31 dias por vez, então olhamos os últimos 30 dias de pedidos pagos (pedido a enviar mais antigo que isso quase não existe)
const dataIso = d => d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
// pedidos pagos que AINDA NÃO FORAM ENVIADOS (como a lista "Para enviar" do UpSeller), mesmo de dias anteriores
// Vendas Mercado Livre: a lista vem da cópia que o servidor mantém (espelho.py); só a primeira leitura depois de o servidor acordar demora
let TROCADOS = {};      // SKU trocado no ML por esta tela: o pedido antigo continua vindo com o SKU de antes
let COPIA = '', TRABALHANDO = false, ATUALIZANDO = false, ULTIMO_USO = Date.now();
const pedirCopia = (contas, extra) => json('/api/vendas/espelho', Object.assign({contas, etapa: $('vEtapa').value, prazo: $('vPrazo').value}, extra));
async function lerCopia(contas){
  for (;;) {
    const d = await comTentativas(() => pedirCopia(contas));
    if (d.pronto) { situacaoCopia(d); return d; }
    const parou = Object.entries(d.contas).find(([, s]) => !s.pronto && !s.lendo && s.erro);
    if (parou) throw new Error(parou[0] + ': ' + parou[1].erro + ' Tente de novo em 1 minuto.');
    const faltam = Object.entries(d.contas).filter(([, s]) => !s.pronto);
    progresso('Lendo as vendas no Mercado Livre (demora só na primeira vez; depois a lista fica guardada e se atualiza sozinha). ' + faltam.map(([c, s]) => c + ': ' + (s.total ? s.feitos + ' de ' + s.total + ' pedidos' : 'lendo a lista…')).join(' · '),
      5 + 55 * faltam.reduce((t, [, s]) => t + (s.total ? s.feitos / s.total : 0), 0) / faltam.length);
    await new Promise(ok => setTimeout(ok, 1500));
  }
}
function situacaoCopia(d, extra){
  const lendo = Object.values(d.contas).some(s => s.lendo), erros = Object.entries(d.contas).filter(([, s]) => s.erro);
  $('vCopia').hidden = false;
  $('vCopiaTxt').textContent = 'Vendas lidas do Mercado Livre: ' + Object.entries(d.contas).map(([c, s]) => c + ' às ' + s.quando).join(' · ') + '. ' + (lendo ? 'Atualizando agora… ' : 'Atualiza sozinho a cada 5 minutos com a tela aberta. ')
    + (extra || '') + erros.map(([c, s]) => 'A última atualização da ' + c + ' falhou: ' + s.erro + ' ').join('');
}
async function buscar(automatica){
  const enviar = true;
  MODO_ENVIAR = enviar;
  const escolhida = $('vEConta').value, contas = escolhida === 'TODAS' ? ['ML19', 'ML44', 'SHOPEE'] : escolhida === 'AMBAS' ? ['ML19', 'ML44'] : [escolhida];
  const hoje = new Date(), ini = new Date(); ini.setDate(ini.getDate() - DIAS_A_ENVIAR);
  const de = dataIso(ini), ate = dataIso(hoje);
  TRABALHANDO = true; COPIA = ''; travarBusca(true); mensagem(''); $('vResultado').hidden = true;
  try {
    FILTRO = {conta: escolhida, de, ate, enviar, etapa: enviar ? $('vEtapa').value : 'todos', prazo: enviar ? $('vPrazo').value : '', expira_horas: enviar && $('vEExpira').value !== '' ? Number($('vEExpira').value) : null};
    UPS = null; UPF.clear(); UPS_FILTRO = 'todos'; $('vUpsRes').textContent = '';
    RAW = []; SEL.clear(); OVR = {}; INFO = {}; PEND = new Set(); RES = {}; IMPOSTOS = {}; VERSAO++;
    DIV = new Map(); DIV_SEL = new Set(); DIV_SO = false; $('vDivCaixa').hidden = true; $('vPainelAviso').hidden = true;
    const andamento = {}; for (const c of contas) andamento[c] = {off: 0, total: 0};
    const mostra = () => progresso(contas.map(c => c + ': ' + (andamento[c].total ? Math.min(andamento[c].off, andamento[c].total) + ' de ' + andamento[c].total + ' pedidos' : 'lendo…')).join(' · ') + (enviar ? ' (só os que faltam enviar)' : ''),
      5 + 55 * contas.reduce((t, c) => t + (andamento[c].total ? Math.min(1, andamento[c].off / andamento[c].total) : 0), 0) / contas.length);
    const pedir = (conta, off) => comTentativas(() => json('/api/vendas/pedidos', {conta, de, ate, offset: off, somente_a_enviar: enviar, etapa: enviar ? $('vEtapa').value : 'todos', prazo: enviar ? $('vPrazo').value : '', expira_horas: enviar && $('vEExpira').value !== '' ? Number($('vEExpira').value) : null}));
    if (DIRETO) { const d = await lerCopia(contas); RAW = d.itens; COPIA = d.versao; }
    else await Promise.all(contas.map(async conta => {          // as duas contas são lidas ao mesmo tempo
      mostra();
      let d = await pedir(conta, 0);                        // 1ª página: descobre o total
      RAW.push(...d.itens); andamento[conta] = {off: d.proximo, total: d.total}; mostra();
      const posicoes = [];
      for (let o = d.proximo; !d.concluido && o < d.total; o += 20) posicoes.push(o);   // o resto das páginas, 4 de cada vez por conta
      let prox = 0;
      await Promise.all([0, 1, 2, 3].map(async () => {
        while (prox < posicoes.length) {
          const o = posicoes[prox++], r = await pedir(conta, o);
          RAW.push(...r.itens); andamento[conta].off += 20; mostra();
        }
      }));
    }));
    if (!RAW.length) { progresso(null); mensagem(DIRETO ? 'Nenhuma venda em "' + NOME_LISTA[$('vPrazo').value] + '" nessa etapa.' : 'Nenhum pedido pago esperando envio nessa etapa.', ''); TRABALHANDO = false; travarBusca(false); return; }
    const skus = [...new Set(RAW.map(r => r.sku).filter(Boolean))]; CAD = {};
    for (let i = 0; i < skus.length; i += 100) {
      progresso('Lendo custos e margens na planilha (' + Math.min(i + 100, skus.length) + ' de ' + skus.length + ' SKUs)…', 60 + 30 * i / skus.length);
      Object.assign(CAD, (await comTentativas(() => json('/api/vendas/cadastro', {skus: skus.slice(i, i + 100)}))).cadastro);
    }
    progresso('Lendo os impostos na planilha (TaxasML)…', 92);
    const contasVistas = [...new Set(RAW.map(r => r.conta))];
    const imp = await comTentativas(() => json('/api/vendas/impostos', {contas: contasVistas}));
    IMPOSTOS = imp.impostos;
    const falhas = Object.entries(imp.erros || {}).map(([c, e]) => c + ': ' + e);
    PERIODO = de === ate ? de.split('-').reverse().join('/') : de.split('-').reverse().join('/') + ' a ' + ate.split('-').reverse().join('/'); DIA = ate;
    if (enviar) PERIODO = (DIRETO ? (FILTRO.prazo === 'proximos' ? 'Próximos dias' : FILTRO.prazo === 'hoje' ? 'Envios de hoje' : 'Atrasadas') + ' (' : 'A enviar hoje (pedidos de ') + PERIODO + ')';
    progresso('Calculando o lucro…', 95);
    await recalcular();
    LOJA = ''; URGENTE = false; aba = 'mogilar'; sub = 'a_enviar'; CLASSES.clear(); UPF.clear(); busca = ''; $('vBusca').value = ''; $('vExpira').value = '';
    if (!LINHAS.some(r => r.grupo !== 'full' && r.grupo === 'a_enviar')) sub = 'todos';
    ETQ = {}; ETQ_VISTOS = new Set(); ETQ_ERRO = '';
    $('vResultado').hidden = false; desenhar(); progresso(null); carregarEtiquetas(); iniciarDivididas(!automatica);
    if (falhas.length && !$('vImposto').value) mensagem('Não consegui ler o imposto da planilha (' + falhas.join(' · ') + '). As vendas dessa conta ficam "Sem dados" até você digitar o imposto no campo.', 'erro');
    if (!automatica) $('vResultado').scrollIntoView({behavior: 'smooth'});
  } catch (err) { COPIA = ''; progresso(null); mensagem(err.message, 'erro'); }
  TRABALHANDO = false; travarBusca(false);
}
// ---------- atualização sozinha (só Vendas Mercado Livre) ----------
// Troca as linhas sem perder o que a pessoa marcou ou digitou. Com um painel aberto ou um campo em edição, espera: nada muda debaixo da mão dela.
const ocupado = () => TRABALHANDO || DIV_ENVIANDO || [...document.querySelectorAll('.painel-preco')].some(p => !p.hidden)
  || (document.activeElement && $('vCorpo').contains(document.activeElement) && document.activeElement.type !== 'checkbox');
const chavesDas = linhas => { const n = {}; return linhas.map(r => { const k = [r.conta, r.pedido, r.mlb, r.sku_orig === SEM_SKU ? '' : r.sku_orig || r.sku || ''].join('|'); n[k] = (n[k] || 0) + 1; return k + '|' + n[k]; }); };
const EDITAVEIS = ['sku', 'sku_orig', 'frete', 'frete_orig', 'frete_editado'];
const edicoes = () => { const e = {}; chavesDas(RAW).forEach((k, i) => { const r = RAW[i]; if (!r.sku_orig && r.frete_editado !== '1') return; e[k] = {}; for (const c of EDITAVEIS) if (r[c] !== undefined && (c.startsWith('sku') ? r.sku_orig : r.frete_editado === '1')) e[k][c] = r[c]; }); return e; };
async function atualizarSozinho(forcar){
  if (ATUALIZANDO || TRABALHANDO || !COPIA) return;
  ATUALIZANDO = true;
  const versao = VERSAO, filtro = FILTRO;
  try {
    const conta = filtro.conta, contas = conta === 'AMBAS' ? ['ML19', 'ML44'] : [conta];
    const d = await json('/api/vendas/espelho', {contas, etapa: filtro.etapa, prazo: filtro.prazo, versao: COPIA, forcar: !!forcar});
    if (versao !== VERSAO) return;
    if (!d.pronto || d.igual) { situacaoCopia(d); return; }
    if (ocupado()) { situacaoCopia(d, 'Há mudanças na lista: elas entram quando você fechar o painel ou sair do campo que está editando. '); return; }
    if (!RAW.length || !d.itens.length) { buscar(true); return; }          // de vazia para cheia (ou o contrário): monta a tela de novo
    for (const x of d.itens) { const n = TROCADOS[x.conta + '|' + (x.anuncio || x.mlb) + '|' + (x.sku || '')]; if (n) x.sku = n; }
    const antes = edicoes(), marca = JSON.stringify(antes), novas = d.itens;
    chavesDas(novas).forEach((k, i) => { if (antes[k]) Object.assign(novas[i], antes[k]); });
    const skus = [...new Set(novas.map(r => r.sku).filter(s => s && !CAD[s]))], cad = {};
    for (let i = 0; i < skus.length; i += 100) Object.assign(cad, (await json('/api/vendas/cadastro', {skus: skus.slice(i, i + 100)})).cadastro);
    const semImposto = [...new Set(novas.map(r => r.conta))].filter(c => !IMPOSTOS[c]);
    const imp = semImposto.length ? (await json('/api/vendas/impostos', {contas: semImposto})).impostos : {};
    if (versao !== VERSAO) return;
    Object.assign(CAD, cad); Object.assign(IMPOSTOS, imp);
    const par = JSON.stringify([parametros(), OVR]), c = await json('/api/vendas/calcular', {linhas: novas, cadastro: cadastroEfetivo(), parametros: parametros()});
    if (versao !== VERSAO || ocupado() || JSON.stringify(edicoes()) !== marca || JSON.stringify([parametros(), OVR]) !== par) return;      // a pessoa mexeu enquanto eu lia: tento na próxima
    const velhas = chavesDas(RAW), marcadas = new Set([...SEL].map(i => velhas[i])), chaves = chavesDas(novas), vistas = new Set(velhas), ficaram = new Set(chaves);
    const entraram = chaves.filter(k => !vistas.has(k)).length, sairam = velhas.filter(k => !ficaram.has(k)).length;
    RAW = novas; LINHAS = c.linhas.map((r, i) => Object.assign(r, {_i: i}));
    SEL = new Set(chaves.map((k, i) => marcadas.has(k) ? i : -1).filter(i => i >= 0)); COPIA = d.versao;
    situacaoCopia(d, entraram || sairam ? 'Na última mudança: ' + entraram + ' linha(s) entraram e ' + sairam + ' saíram. ' : '');
    desenhar(); carregarEtiquetas();
    if ([...DIV.values()].some(x => x.estado === 'lendo')) lerEstadosDivididas();
  } catch (e) { $('vCopiaTxt').textContent = 'Não consegui atualizar agora (' + e.message + '). A lista abaixo é a da última leitura; tento de novo sozinho.'; }
  finally { ATUALIZANDO = false; }
}
// cadastro da planilha + o que foi digitado na tela (custo e margem mínima valem para o SKU inteiro)
function cadastroEfetivo(){
  const c = JSON.parse(JSON.stringify(CAD));
  for (const [k, o] of Object.entries(OVR)) {
    const b = c[k] || {custo: null, margem: null, margem_full: null};
    if (o.custo !== undefined) b.custo = o.custo;
    if (o.meta !== undefined) { b.margem = o.meta; b.margem_full = o.meta; }
    c[k] = b;
  }
  return c;
}
async function recalcular(){
  const d = await json('/api/vendas/calcular', {linhas: RAW, cadastro: cadastroEfetivo(), parametros: parametros()});
  LINHAS = d.linhas.map((r, i) => Object.assign(r, {_i: i}));
}
let temporizador = null;
function recalcularDepois(){
  if (!RAW.length) return;
  clearTimeout(temporizador);
  temporizador = setTimeout(async () => { try { mensagem(''); await recalcular(); desenhar(); } catch (e) { mensagem(e.message, 'erro'); } }, 500);
}
for (const id of ['vImposto', 'vMargem']) $(id).oninput = recalcularDepois;

// ---------- escopo da tela ----------
let LOJA = '';                       // '' = todas as lojas da busca
const daLoja = r => !LOJA || r.conta === LOJA;
const daAba = r => daLoja(r) && (aba === 'full' ? r.grupo === 'full' : r.grupo !== 'full');
const noSub = r => aba === 'full' || sub === 'todos' || r.grupo === sub;
const podeMarcar = r => r.grupo === 'a_enviar';
const chaveInfo = r => [r.conta, r.mlb, r.custo_unit, r.meta, r.imposto_pct].join('|');
const precisaPreco = r => (r.classe === 'abaixo' || r.classe === 'prejuizo') && r.custo_unit && r.imposto_pct !== null && r.imposto_pct !== undefined;
const RANK = {sem_dados: 0, prejuizo: 1, abaixo: 2, dentro: 3};
// sem dados (para a pessoa completar custo/margem; agrupados por SKU) → prejuízo (maior primeiro) → abaixo da margem (maior perda primeiro) → dentro da margem (do menor ao maior lucro)
function ordem(a, b){
  if (RANK[a.classe] !== RANK[b.classe]) return RANK[a.classe] - RANK[b.classe];
  if (a.classe === 'prejuizo' || a.classe === 'abaixo') return (b.perda || 0) - (a.perda || 0);
  if (a.classe === 'dentro') return a.lucro - b.lucro;
  return String(a.sku || a.mlb).localeCompare(String(b.sku || b.mlb)) || String(a.pedido).localeCompare(String(b.pedido));
}
const naUps = r => !!UPS && (UPS.has(String(r.pedido)) || (!!r.pack_id && UPS.has(String(r.pack_id))) || (!!r.pedido_upseller && UPS.has(String(r.pedido_upseller))));   // o número do UpSeller pode ser o do pedido ou o do carrinho
const soUps = r => !!r.pedido_upseller;      // linha trazida só porque está no UpSeller (a busca não tinha trazido)
// filtro "expira em X horas" (como o Modo Rápido do UpSeller): prazo de despacho até agora + X h; vencidos entram; sem prazo conhecido continua na lista
const expiraEm = r => { const h = $('vExpira').value; if (h === '' || !r.limite_dt) return true; const t = Date.parse(r.limite_dt); return Number.isNaN(t) || t <= Date.now() + Number(h) * 3600000; };
// "Enviar primeiro": só o que já pode ser despachado (fora as que o ML ainda não liberou), do prazo mais antigo ao mais novo; sem prazo conhecido no fim
let URGENTE = false;
const podeDespachar = r => r.grupo === 'a_enviar' && r.substatus !== 'buffered';
const ordemUrgente = (a, b) => (a.limite_envio || '9999').localeCompare(b.limite_envio || '9999') || String(a.limite_dt || '').localeCompare(String(b.limite_dt || '')) || String(a.data).localeCompare(String(b.data));
function urgencia(r){
  if (!podeDespachar(r)) return '';
  if (!r.limite_envio) return el('div', {class: 'mlbs'}, 'sem prazo informado: confira no Mercado Livre');
  const dias = Math.round((Date.parse(dataIso(new Date())) - Date.parse(r.limite_envio)) / 86400000);
  if (dias < 0) return '';
  return el('div', {}, el('span', {class: 'tag ' + (dias ? 'v-prejuizo' : 'v-abaixo')}, dias ? 'atrasada ' + dias + (dias === 1 ? ' dia' : ' dias') : 'enviar hoje'));
}
function visiveis(){
  const q = busca.trim().toLowerCase();      // os botões do UpSeller NÃO mexem nesta lista: eles só filtram a tabela da caixa "Conferir com o UpSeller"
  return LINHAS.filter(r => daAba(r) && noSub(r) && (!URGENTE || podeDespachar(r)) && (!DIV_SO || dividida(r)) && (!CLASSES.size || CLASSES.has(r.classe)) && (!UPS || !UPF.size || (UPF.has('no') && naUps(r)) || (UPF.has('fora') && !naUps(r))) && expiraEm(r)
    && (!q || [r.pedido, r.pack_id, r.envio_id, r.pedido_upseller, r.sku, r.titulo, r.mlb].join(' ').toLowerCase().includes(q))).sort(URGENTE ? ordemUrgente : ordem);
}

const infoDe = r => INFO[chaveInfo(r)];
const selecionavel = r => { const i = infoDe(r); return !!(i && i.acao === 'subir'); };

// ---------- tela ----------
function copiarTexto(t){
  if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(t);
  return new Promise((ok, falha) => { const a = el('textarea', {value: t}); document.body.append(a); a.select(); try { document.execCommand('copy') ? ok() : falha(new Error('copiar')); } catch (e) { falha(e); } a.remove(); });
}
function botaoCopiar(texto){
  const b = el('button', {class:'copiar', type:'button', title:'Copiar o número do pedido', 'aria-label':'Copiar o número do pedido'}, '⧉');
  b.onclick = async e => { e.stopPropagation(); try { await copiarTexto(String(texto)); b.textContent = '✓'; } catch (err) { b.textContent = '!'; } setTimeout(() => { b.textContent = '⧉'; }, 1200); };
  return b;
}
// conferência com o UpSeller: a pessoa cola os números dos pedidos de lá; a tela marca os daqui que não estão lá
let UPS = null, UPS_FILTRO = 'todos';   // UPS_FILTRO: todos | ambos (UpSeller e site) | so_site (site, não UpSeller) | so_ups (UpSeller, não veio no site)
// números de pedido: Mercado Livre = 12+ dígitos; Shopee = 6 dígitos + 8 letras/números (ex.: 261104CDT9QASE)
const numerosDe = t => new Set((String(t || '').toUpperCase().match(/\b(\d{12,}|\d{6}[0-9A-Z]{8})\b/g) || []));
const chavesSite = () => { const c = new Set(); for (const r of LINHAS) if (!soUps(r)) { c.add(String(r.pedido)); if (r.pack_id) c.add(String(r.pack_id)); } return c; };
function conferirUpseller(manter){
  const nums = numerosDe($('vUpsTexto').value), r = $('vUpsRes');
  if (!nums.size) { UPS = null; UPF.clear(); UPS_FILTRO = 'todos'; r.textContent = 'Cole os números dos pedidos do UpSeller (Mercado Livre: 12 dígitos ou mais; Shopee: como 261104CDT9QASE).'; desenhar(); return; }
  UPS = nums; if (!manter) UPS_FILTRO = 'todos';
  const site = chavesSite(), foraSet = new Set(), ambosSet = new Set();
  for (const x of LINHAS) if (!soUps(x)) (naUps(x) ? ambosSet : foraSet).add(String(x.pedido));
  const fora = [...foraSet], semAqui = [...nums].filter(n => !site.has(n));
  const cancUps = semAqui.filter(n => UPS_CANC.has(n)), semAquiVivos = semAqui.filter(n => !UPS_CANC.has(n));
  const noUpsSite = nums.size - semAqui.length, pl = PLANILHA && PLANILHA.ml === nums.size ? PLANILHA : null;
  const linhasTxt = pl ? (pl.arquivos > 1 ? 'As ' + pl.arquivos + ' planilhas têm ' : 'A planilha tem ') + pl.linhas + ' linhas: ' + pl.ml + ' pedidos do Mercado Livre e da Shopee' + (pl.outras ? ' + ' + pl.outras + ' de outras lojas (não entram na conta)' : '') + (pl.repetidos ? ' + ' + pl.repetidos + ' repetidos' : '') + '. ' : '';
  r.replaceChildren(document.createTextNode(linhasTxt + 'Dos ' + nums.size + ' pedidos do UpSeller: ' + noUpsSite + ' estão no site e ' + semAqui.length + ' não vieram na busca' + (cancUps.length ? ' (' + cancUps.length + ' deles o próprio UpSeller marca como Cancelado, então não precisam vir)' : '') + (semAquiVivos.length ? ': ' + semAquiVivos.slice(0, 30).join(', ') + (semAquiVivos.length > 30 ? '…' : '') : '') + '. O site trouxe ' + (foraSet.size + ambosSet.size) + ' pedidos, e ' + foraSet.size + ' deles não estão no UpSeller. '));
  const opc = [['todos', 'Todos'], ['ambos', 'Só os que estão no UpSeller e no site (' + noUpsSite + ')'], ['so_site', 'Só os que estão no site e não no UpSeller (' + fora.length + ')'], ['so_ups', 'Só os que estão no UpSeller e não apareceram no site (' + (semAquiVivos.length + cancUps.filter(n => UPS_MAE[n]).length) + ')']];
  const grupo = el('div', {class:'filtros'}); for (const [k, nome] of opc) grupo.append(el('button', {type:'button', class: UPS_FILTRO === k ? 'on' : '', onclick: () => { UPS_FILTRO = k; conferirUpseller(true); }}, nome));
  r.append(grupo);
  desenharCaixaUps();
  desenhar();
}
// anexar a planilha do UpSeller: lê os números e, para os que NÃO vieram aqui, pergunta ao Mercado Livre o motivo
let UPS_MAE = {}, UPS_CANC = new Set(), PLANILHA = null, UPS_CONTA = {}, FILTRO = {de: '', ate: '', enviar: false, etapa: 'todos', prazo: ''};
const MAX_PLANILHAS = 3;
async function anexarUpseller(arquivos){
  const r = $('vUpsRes'); r.textContent = 'Lendo ' + (arquivos.length > 1 ? 'as ' + arquivos.length + ' planilhas' : 'a planilha') + '…'; $('vUpsMotivosCx').hidden = true;
  try {
    UPS_CONTA = {}; UPS_CANC = new Set(); UPS_MAE = {};
    const todos = new Map(); let linhas = 0, outras = 0, repetidos = 0;
    for (const arquivo of arquivos) {
      const fd = new FormData(); fd.append('planilha', arquivo);
      const resp = await fetch('/api/vendas/upseller-ler', {method:'POST', body: fd});
      if (resp.status === 401) { location.href = '/login'; return; }
      let d = null; try { d = await resp.json(); } catch(e) {}
      if (!resp.ok || !d || d.ok === false) throw new Error(arquivo.name + ': ' + ((d && d.error) || ('Erro ' + resp.status)));
      linhas += d.linhas; outras += d.outras_lojas || 0; repetidos += d.repetidos || 0;
      for (const p of d.pedidos) {
        if (todos.has(p.pedido)) { repetidos++; continue; }       // o mesmo pedido em duas planilhas conta uma vez só
        todos.set(p.pedido, p); UPS_CONTA[p.pedido] = p.conta;
        if (p.cancelado) UPS_CANC.add(p.pedido);
        if (p.mae) UPS_MAE[p.pedido] = Object.assign({conta: p.conta}, p.mae);
      }
    }
    PLANILHA = {linhas, ml: todos.size, outras, repetidos, arquivos: arquivos.length};
    $('vUpsTexto').value = [...todos.keys()].join('\n');
    conferirUpseller();
    await explicarFaltantes();
  } catch (e) { r.textContent = 'Não consegui ler a planilha: ' + e.message; }
}
let UPS_FALTAM = [];        // linhas "no UpSeller e não vieram no site" (com o motivo), preenchidas por explicarFaltantes
// tabela da caixa do UpSeller: os botões de cima só filtram ESTA tabela (a lista de vendas fica como está)
function desenharCaixaUps(){
  const cx = $('vUpsMotivosCx'), corpo = $('vUpsMotivos');
  if (!UPS) { cx.hidden = true; corpo.replaceChildren(); return; }
  const porPedido = (filtro, texto) => { const v = new Map(); for (const x of LINHAS) if (!soUps(x) && filtro(x) && !v.has(String(x.pedido))) v.set(String(x.pedido), {pedido: String(x.pedido), conta: x.conta, situacao: x.status_rotulo || '', motivo: texto}); return [...v.values()]; };
  const ambos = porPedido(naUps, 'Está no UpSeller e no site'), soSite = porPedido(x => !naUps(x), 'Está no site e não está na planilha do UpSeller');
  const linhas = UPS_FILTRO === 'ambos' ? ambos : UPS_FILTRO === 'so_site' ? soSite : UPS_FILTRO === 'so_ups' ? UPS_FALTAM : [...UPS_FALTAM, ...ambos, ...soSite];
  cx.hidden = !linhas.length;
  corpo.replaceChildren(...linhas.map(x => el('tr', {}, el('td', {}, el('span', {class:'pedido-n'}, x.pedido, botaoCopiar(x.pedido))), el('td', {}, x.conta || '—'), el('td', {}, x.situacao || '—'), el('td', {}, x.motivo))));
}
async function explicarFaltantes(){
  const site = chavesSite(), faltam = [...(UPS || [])].filter(n => !site.has(n)), cx = $('vUpsMotivosCx'), corpo = $('vUpsMotivos');
  UPS_FALTAM = []; if (!faltam.length) { desenharCaixaUps(); return; }
  const canc = faltam.filter(n => UPS_CANC.has(n)), vivos = faltam.filter(n => !UPS_CANC.has(n));
  const limite = vivos.slice(0, 200), res = $('vUpsMotivoTxt'), base = '';
  const linhas = [];
  for (let i = 0; i < limite.length; i += 8) {
    res.textContent = 'Descobrindo o motivo… ' + Math.min(i + 8, limite.length) + ' de ' + limite.length;
    try {
      const d = await comTentativas(() => json('/api/vendas/diagnostico-pedidos', Object.assign({}, FILTRO, {somente_a_enviar: FILTRO.enviar, pedidos: limite.slice(i, i + 8).map(n => ({pedido: n, conta: UPS_CONTA[n] || ''}))})));
      for (const x of d.resultados) linhas.push(x);
    } catch (e) { for (const n of limite.slice(i, i + 8)) linhas.push({pedido: n, conta: UPS_CONTA[n] || '', situacao: '', motivo: 'Não consegui consultar agora (' + e.message + ')'}); }
    UPS_FALTAM = linhas.map(x => Object.assign({}, x, {motivo: x.motivo || 'Deveria ter aparecido: busque de novo (pode ter sido só uma falha de leitura do Mercado Livre).'})); desenharCaixaUps();
  }
  const grupos = new Map(); for (const x of linhas) { const k = x.motivo ? x.motivo.replace(/"[^"]*"/g, '“…”').replace(/\d{2}\/\d{2}/g, 'dd/mm') : 'Deveria ter aparecido'; grupos.set(k, (grupos.get(k) || 0) + 1); }
  for (const n of canc) linhas.push({pedido: n, conta: UPS_CONTA[n] || '', situacao: 'Cancelado no UpSeller', motivo: UPS_MAE[n] ? 'Venda separada em pacotes: entrou na lista como venda mãe, com o valor total da venda (valores do UpSeller)' : 'O próprio UpSeller marca este pedido como Cancelado (o Mercado Livre cancelou ou separou a venda em pacotes novos). Não precisa vir na lista'});
  UPS_FALTAM = linhas.map(x => Object.assign({}, x, {motivo: x.motivo || 'Deveria ter aparecido: busque de novo (pode ter sido só uma falha de leitura do Mercado Livre).'})); desenharCaixaUps();
  await trazerFaltantes(limite, canc.filter(n => UPS_MAE[n]));
  res.textContent = 'Motivos dos ' + linhas.length + ' que faltam' + (canc.length ? ' (' + canc.length + ' cancelados no UpSeller)' : '') + ': ' + [...grupos].sort((a, b) => b[1] - a[1]).map(([k, v]) => v + ' × ' + k).join(' | ') + (vivos.length > limite.length ? ' (mostrei só os primeiros ' + limite.length + ')' : '');
}
$('vUpsArquivo').onchange = e => {
  const fs = [...e.target.files]; e.target.value = '';
  if (!fs.length) return;
  if (fs.length > MAX_PLANILHAS) { $('vUpsRes').textContent = 'Escolha no máximo ' + MAX_PLANILHAS + ' planilhas de uma vez (você escolheu ' + fs.length + ').'; return; }
  anexarUpseller(fs);
};
// coloca na lista (com lucro e margem) os pedidos que estão no UpSeller e a busca não trouxe
function linhasDaMae(n){
  const m = UPS_MAE[n], soma = m.itens.reduce((t, i) => t + i.preco * i.quantidade, 0), arred = v => v === null || v === undefined ? null : Math.round(v * 100) / 100;
  return m.itens.map(i => { const venda = arred(i.preco * i.quantidade), parte = soma > 0 ? venda / soma : 1 / m.itens.length;
    return {conta: m.conta, pedido: n, pack_id: n, pedido_upseller: n, data: m.data, mlb: i.mlb, sku: i.sku, titulo: i.titulo, quantidade: i.quantidade, venda,
      tarifa: arred(m.tarifa === null ? null : m.tarifa * parte), frete: arred(m.frete === null ? null : m.frete * parte), grupo: 'a_enviar', logistica: '', status_envio: '', substatus: '',
      status_rotulo: 'Venda separada (valor da venda mãe)', obs: 'Venda separada em pacotes pelo Mercado Livre: valor total, tarifa e frete da venda mãe, como no UpSeller', preco_ml: null}; });
}
async function trazerFaltantes(numeros, maes = []){
  RAW = RAW.filter(r => !r.pedido_upseller);
  for (const n of maes) RAW.push(...linhasDaMae(n));
  const lotes = []; for (let i = 0; i < numeros.length; i += 8) lotes.push(numeros.slice(i, i + 8));
  let prox = 0, ignorados = 0;
  const msg = $('vUpsMotivoTxt');
  await Promise.all([0, 1, 2].map(async () => {
    while (prox < lotes.length) {
      const lote = lotes[prox++];
      try {
        const d = await comTentativas(() => json('/api/vendas/pedidos-por-numero', {pedidos: lote.map(n => ({pedido: n, conta: UPS_CONTA[n] || ''}))}));
        RAW.push(...d.itens); ignorados += d.ignorados.length;
        msg.textContent = 'Trazendo para a lista os pedidos do UpSeller que faltavam… ' + RAW.filter(r => r.pedido_upseller).length + ' linhas';
      } catch (e) { ignorados += lote.length; }
    }
  }));
  const novos = RAW.filter(r => r.pedido_upseller);
  if (!novos.length) return 0;
  const faltaSku = [...new Set(novos.map(r => r.sku).filter(k => k && !CAD[k]))];
  for (let i = 0; i < faltaSku.length; i += 100) Object.assign(CAD, (await comTentativas(() => json('/api/vendas/cadastro', {skus: faltaSku.slice(i, i + 100)}))).cadastro);
  const contasNovas = [...new Set(novos.map(r => r.conta))].filter(c => !IMPOSTOS[c]);
  if (contasNovas.length) { try { Object.assign(IMPOSTOS, (await json('/api/vendas/impostos', {contas: contasNovas})).impostos); } catch (e) {} }
  await recalcular(); conferirUpseller(true);
  return novos.length;
}
function resumoEnvio(){
  const p = $('vResumoEnvio'); p.hidden = !MODO_ENVIAR || !LINHAS.length; if (p.hidden) return;
  const por = new Map(), pedidos = new Set();
  for (const r of LINHAS) { const k = (r.status_rotulo || '—').replace(/ · enviar até.*$/, ''), id = r.conta + '|' + r.pedido; pedidos.add(id); if (!por.has(k)) por.set(k, new Set()); por.get(k).add(id); }
  const faltas = new Map();
  for (const r of LINHAS) if (r.classe === 'sem_dados') for (const f of String(r.pendencias || 'motivo não informado').split(',')) { const k = f.trim() || 'motivo não informado'; faltas.set(k, (faltas.get(k) || 0) + 1); }
  const semDados = faltas.size ? ' Sem dados para calcular (linhas): ' + [...faltas].sort((a, b) => b[1] - a[1]).map(([k, v]) => k + ' ' + v).join(' · ') + '.' : '';
  const semPrazo = DIRETO ? new Set(LINHAS.filter(r => !r.limite_envio).map(r => r.conta + '|' + r.pedido)).size : 0;
  p.textContent = (DIRETO ? NOME_LISTA[FILTRO.prazo] + '. ' : '') + pedidos.size + ' pedido(s) esperando envio, por situação no Mercado Livre: ' + [...por].sort((a, b) => b[1].size - a[1].size).map(([k, v]) => k + ' ' + v.size).join(' · ') + '. (Um pedido com vários produtos aparece em várias linhas abaixo.)' + semDados + (semPrazo ? ' ' + semPrazo + ' pedido(s) sem prazo informado pelo Mercado Livre (por exemplo, entrega a combinar) entram nas duas listas: confira no Mercado Livre.' : '');
}
// filtro por loja da lista já carregada; escolher uma loja desmarca as vendas das outras (nenhuma ação pega venda que não está à vista)
function escolherLoja(conta){
  LOJA = conta;
  const fora = conta ? LINHAS.filter(r => SEL.has(r._i) && !daLoja(r)) : [];
  fora.forEach(r => SEL.delete(r._i));
  for (const id of ['vPainelEtq', 'vPainelPreco', 'vPainelSku', 'vPainelPausar']) $(id).hidden = true;
  mensagem(fora.length ? 'Mostrando só ' + conta + '. ' + fora.length + ' venda(s) marcada(s) de outra loja foram desmarcadas.' : '', 'ok');
  desenhar();
}
function desenharLojas(){
  const lb = $('vLojas'), contas = [...new Set(LINHAS.map(r => r.conta))].sort();
  lb.hidden = contas.length < 2; if (lb.hidden) { lb.replaceChildren(); return; }
  lb.replaceChildren(el('span', {class: 'mlbs'}, 'Loja: '), ...['', ...contas].map(c => el('button', {type: 'button', class: LOJA === c ? 'on' : '', onclick: () => escolherLoja(c)},
    (c === 'SHOPEE' ? 'Shopee' : c || 'Todas') + ' (' + LINHAS.filter(r => !c || r.conta === c).length + ')')));
}
function desenhar(){
  resumoEnvio();
  const esc = LINHAS.filter(r => daAba(r) && noSub(r)), c = {prejuizo: 0, abaixo: 0, dentro: 0, sem_dados: 0}; let prej = 0, deixou = 0;
  esc.forEach(r => { c[r.classe]++; if (r.perda_tipo === 'prejuizo') prej += r.perda; else if (r.perda_tipo === 'deixou') deixou += r.perda; });
  const marcados = LINHAS.filter(r => SEL.has(r._i) && podeMarcar(r));        // as marcadas que ainda serão enviadas por você = lista "Não enviar"
  const cartoes = [
    el('div', {class:'card'}, el('b', {}, num(esc.length)), el('span', {}, 'itens vendidos (nesta lista)')),
    el('div', {class:'card destaque'}, el('b', {}, num(c.dentro)), el('span', {}, 'dentro da margem')),
    el('div', {class:'card'}, el('b', {}, num(c.abaixo)), el('span', {}, 'abaixo da margem · deixou de ganhar ' + brl(deixou))),
    el('div', {class:'card risco'}, el('b', {}, num(c.prejuizo)), el('span', {}, 'com prejuízo · perdeu ' + brl(prej))),
    el('div', {class:'card'}, el('b', {}, num(c.sem_dados)), el('span', {}, 'sem dados (digite o custo ou a margem na linha)'))];
  if (SEL.size) cartoes.push(el('div', {class:'card risco'}, el('b', {}, num(SEL.size)), el('span', {}, 'vendas marcadas')));
  $('vCartoes').replaceChildren(...cartoes);
  desenharLojas();
  const daqui = LINHAS.filter(daLoja), ab = $('vAbas'); ab.replaceChildren();
  for (const [k, nome, n] of [['mogilar', 'Vendas Mogilar (não Full)', daqui.filter(r => r.grupo !== 'full').length], ['full', 'Vendas Full', daqui.filter(r => r.grupo === 'full').length]])
    ab.append(el('button', {class: k === aba ? 'on' : '', onclick: () => { aba = k; CLASSES.clear(); UPF.clear(); desenhar(); }}, nome + ' (' + n + ')'));
  const gb = $('vGrupos'); gb.replaceChildren(); gb.hidden = aba === 'full';
  if (aba !== 'full') for (const [k, nome] of [['a_enviar', 'A enviar'], ['enviado', 'Já enviados'], ['todos', 'Todas']])
    gb.append(el('button', {class: k === sub ? 'on' : '', onclick: () => { sub = k; desenhar(); }}, nome + ' (' + (k === 'todos' ? daqui.filter(r => r.grupo !== 'full').length : daqui.filter(r => r.grupo === k).length) + ')'));
  const cb = $('vClasses'); cb.replaceChildren();
  const alterna = (conj, ...ks) => { const todos = ks.every(k => conj.has(k)); for (const k of ks) { if (todos) conj.delete(k); else conj.add(k); } desenhar(); };
  cb.append(el('button', {class: !CLASSES.size ? 'on' : '', onclick: () => { CLASSES.clear(); desenhar(); }}, 'Todas (' + esc.length + ')'));
  for (const [k, nome, ks] of [['ruins', 'Abaixo da margem + prejuízo', ['abaixo', 'prejuizo']], ['prejuizo', 'Prejuízo', ['prejuizo']], ['abaixo', 'Abaixo da margem', ['abaixo']], ['dentro', 'Dentro da margem', ['dentro']], ['sem_dados', 'Sem dados', ['sem_dados']]])
    cb.append(el('button', {class: ks.every(x => CLASSES.has(x)) ? 'on' : '', title: 'Clique em mais de um para juntar os filtros', onclick: () => alterna(CLASSES, ...ks)}, nome + ' (' + (k === 'ruins' ? (c.abaixo || 0) + (c.prejuizo || 0) : (c[k] || 0)) + ')'));
  const ub = $('vUpsFiltro'); ub.replaceChildren(); ub.hidden = !UPS;
  if (UPS) {
    ub.append(el('span', {class: 'mlbs'}, 'UpSeller: '));
    ub.append(el('button', {class: !UPF.size ? 'on' : '', onclick: () => { UPF.clear(); desenhar(); }}, 'Todas (' + esc.length + ')'));
    for (const [k, nome, n] of [['no', 'Encontradas no UpSeller', esc.filter(naUps).length], ['fora', 'Não encontradas no UpSeller', esc.filter(r => !naUps(r)).length]])
      ub.append(el('button', {class: UPF.has(k) ? 'on' : '', title: 'Pode ligar junto com os filtros de situação acima', onclick: () => alterna(UPF, k)}, nome + ' (' + n + ')'));
  }
  { const b = $('vUrgente'); b.hidden = aba === 'full'; b.className = URGENTE ? 'on' : ''; b.textContent = 'Enviar primeiro (' + esc.filter(podeDespachar).length + ')'; }
  cabecalho();
  const lista = visiveis(), corpo = $('vCorpo'); corpo.replaceChildren(...lista.map(linha));
  $('vVazio').hidden = lista.length > 0;
  const nEx = SEL.size; $('vBaixarSel').disabled = !nEx; $('vBaixarSel').textContent = 'Baixar Excel das vendas marcadas (' + nEx + ')';
  const te = $('vTodosSel'); if (te) { te.checked = lista.length > 0 && lista.every(r => SEL.has(r._i)); te.disabled = !lista.length; }
  $('vBaixarNao').disabled = !marcados.length; $('vBaixarNao').textContent = 'Baixar lista “Não enviar” (' + marcados.length + ')';
  $('vMarcarRuins').disabled = !lista.some(r => r.classe === 'abaixo' || r.classe === 'prejuizo'); $('vLimpar').disabled = !SEL.size;
  const sel = LINHAS.filter(r => SEL.has(r._i) && selecionavel(r));
  { const n = new Set(LINHAS.filter(r => SEL.has(r._i)).map(r => r.conta + '|' + r.mlb)).size; $('vSku').disabled = !n; $('vPausar').disabled = !n; $('vSku').textContent = 'Trocar pelo SKU novo (' + n + ')'; $('vPausar').textContent = 'Pausar anúncios selecionados (' + n + ')'; }
  { const nE = LINHAS.filter(r => SEL.has(r._i)).length;
    $('vEtqGerar').disabled = !nE; $('vEtqGerar40').disabled = !nE; $('vEtqGerada').disabled = !nE; $('vEtqCancelada').disabled = !nE;
    $('vEtqGerar').textContent = 'Gerar etiqueta 60×40 (' + nE + ')'; $('vEtqGerar40').textContent = 'Gerar etiqueta 40×40 (' + nE + ')'; $('vEtqGerada').textContent = 'Marcar etiqueta gerada (' + nE + ')'; $('vEtqCancelada').textContent = 'Marcar etiqueta cancelada (' + nE + ')'; }
  $('vPreco').disabled = !sel.length; $('vPreco').textContent = 'Atualizar preço no ' + (DIRETO ? 'Mercado Livre' : 'anúncio — ML e Shopee') + ' (' + sel.length + ')';
  { // explica por que marcadas não entram no preço (nada some em silêncio)
    const m = LINHAS.filter(r => SEL.has(r._i)); let ja = 0, calc = 0, bloq = 0, sem = 0;
    for (const r of m) { if (selecionavel(r)) continue; const i = infoDe(r); if (!precisaPreco(r)) sem++; else if (!i) calc++; else if (i.acao === 'ok') ja++; else bloq++; }
    const partes = [];
    if (ja) partes.push(ja + ' já atingem a margem com o preço de hoje no Mercado Livre');
    if (calc) partes.push(calc + ' ainda calculando o preço novo');
    if (bloq) partes.push(bloq + ' bloqueadas (passe o mouse na coluna do preço novo para ver o motivo)');
    if (sem) partes.push(sem + ' sem custo/imposto ou dentro da margem');
    $('vPrecoDica').textContent = m.length && !sel.length ? 'Nenhuma marcada pode ter o preço atualizado: ' + partes.join('; ') + '.' : (partes.length ? 'Fora da atualização de preço: ' + partes.join('; ') + '.' : '');
  }
  const negs = daqui.filter(r => r.classe === 'prejuizo' || r.classe === 'abaixo').length; $('vBaixarNeg').disabled = !negs; $('vBaixarNeg').textContent = 'Baixar Excel dos prejuízos e abaixo da margem (' + negs + ')'; $('vBaixarDia').textContent = 'Baixar todas as vendas' + (LOJA ? ' da ' + LOJA : '') + ' (Excel)';
  resumoManual();
  desenharDivididas();
  buscarPrecos();
}
function cabecalho(){
  const t = (txt, cls, dica) => el('th', {class: cls || '', title: dica || ''}, txt);
  const cols = [];
  cols.push(el('th', {class:'chk', title:'Marcar as vendas: vale para baixar em Excel, atualizar o preço (só as que podem) e a lista “Não enviar” (só as que ainda serão enviadas)'}, Object.assign(el('input', {type:'checkbox', id:'vTodosSel', title:'Marcar/desmarcar tudo que está na tela'}), {onchange: e => { visiveis().forEach(r => { if (e.target.checked) SEL.add(r._i); else SEL.delete(r._i); }); desenhar(); }})), t('Situação'), DIRETO ? null : t('UpSeller', '', 'OK = esta venda está na lista que você colou do UpSeller'), t('OK etiqueta', '', 'Gerada = você já marcou que a etiqueta deste pedido foi gerada (não precisa gerar de novo). Cancelada = a etiqueta foi cancelada. Vem da aba Etiquetas da planilha.'), t('Prejuízo / deixou de ganhar', 'n', 'Prejuízo (vermelho) ou quanto deixou de ganhar para chegar na margem mínima'), t('Conta'), t('Pedido'), t('Nº do envio', '', 'Número do envio (o #4841… do Mercado Livre) e número da venda no Mercado Livre. Qualquer um deles funciona na busca.'), t('SKU'), t('Status do envio'), t('MLB'), t('Produto'),
    t('Qtd', 'n'), t('Venda', 'n'), t('Tarifa', 'n', 'Mercado Livre: tarifa de venda. Shopee: venda − o que a Shopee vai pagar (comissão, taxa de serviço, cupom da loja e frete)'), t('Frete', 'n', 'Digite para corrigir o frete desta venda (só nesta tela)'), t('Imposto', 'n'), t('Custo unit.', 'n', 'Digite para corrigir ou preencher (vale para o SKU todo, só nesta tela)'), t('Lucro', 'n'), t('Margem', 'n'),
    t('Margem mínima', 'n', 'Digite para corrigir ou preencher (vale para o SKU todo, só nesta tela)'), t('Preço no anúncio', 'n'), t('Preço necessário', 'n', 'Preço do anúncio para atingir a margem mínima, com tarifa e frete reais'),
    t('Envio'));
  $('vCab').replaceChildren(...cols.filter(Boolean));
}
function campoEditavel(r, campo){
  const k = chaveSku(r), editado = OVR[k] && OVR[k][campo] !== undefined;
  const atual = campo === 'custo' ? r.custo_unit : r.meta;
  const i = el('input', {type:'number', min:0, step:'0.01', value: atual === null || atual === undefined ? '' : atual, placeholder: '—', class: editado ? 'editado' : '', title: editado ? 'Valor digitado por você (a planilha não foi alterada)' : (campo === 'meta' && r.meta_origem === 'padrão' ? 'Margem padrão: digite a margem deste produto' : 'Valor da planilha')});
  i.onchange = () => {
    const txt = String(i.value).replace(',', '.').trim(), v = Number(txt);
    OVR[k] = OVR[k] || {};
    if (txt === '') delete OVR[k][campo]; else if (Number.isFinite(v) && v >= 0 && !(campo === 'custo' && v === 0)) OVR[k][campo] = v; else { mensagem('Digite um número válido.', 'erro'); desenhar(); return; }
    if (!Object.keys(OVR[k]).length) delete OVR[k];
    mensagem(''); recalcular().then(() => { INFO = {}; desenhar(); }).catch(e => mensagem(e.message, 'erro'));
  };
  return i;
}

// ---------- SKU editável na própria linha (só nesta tela; gravar no Mercado Livre é um botão à parte, com confirmação) ----------
const SEM_SKU = '(sem SKU)';
const skuEditado = r => !!r.sku_orig && r.sku_orig !== r.sku;
function campoSku(r){
  const editado = skuEditado(r);
  const i = el('input', {type:'text', maxLength:100, value: r.sku || '', placeholder: 'sem SKU', class: editado ? 'editado' : '', title: editado ? 'SKU alterado só nesta tela (no Mercado Livre era: ' + (r.sku_orig === SEM_SKU ? 'sem SKU' : r.sku_orig) + '). Marque a venda e use “Trocar pelo SKU novo”.' : 'Clique para trocar o SKU desta venda: o custo é buscado na planilha e o lucro recalculado'});
  i.onchange = async () => {
    const novo = String(i.value).trim().slice(0, 100), atual = r.sku || '';
    if (novo === atual) return;
    const alvo = RAW.filter(x => x.conta === r.conta && x.pedido === r.pedido && x.mlb === r.mlb && (x.sku || '') === atual);
    if (!alvo.length) { desenhar(); return; }
    try {
      mensagem('Buscando o custo do SKU ' + (novo || '(vazio)') + '…', 'ok');
      for (const x of alvo) {
        if (!x.sku_orig) x.sku_orig = atual || SEM_SKU;
        x.sku = novo;
        if (x.sku_orig === (novo || SEM_SKU)) delete x.sku_orig;      // voltou ao SKU original
      }
      if (novo && !CAD[novo]) Object.assign(CAD, (await comTentativas(() => json('/api/vendas/cadastro', {skus: [novo]}))).cadastro);
      await recalcular(); INFO = {}; mensagem(''); desenhar();
    } catch (e) { mensagem(e.message, 'erro'); desenhar(); }
  };
  return i;
}

// ---------- frete editável na própria linha (só nesta tela: vale para esta venda; o lucro é recalculado) ----------
const freteEditado = r => r.frete_editado === '1';
function campoFrete(r){
  const ed = freteEditado(r);
  const i = el('input', {type:'number', min:0, step:'0.01', value: r.frete === null || r.frete === undefined ? '' : r.frete, placeholder: '—', class: ed ? 'editado' : '',
    title: ed ? 'Frete digitado por você (no Mercado Livre era ' + (r.frete_orig === null || r.frete_orig === undefined ? 'desconhecido' : brl(r.frete_orig)) + '). Vale só para esta venda, nesta tela.' : 'Frete do vendedor lido do Mercado Livre. Digite para corrigir (vale só para esta venda, nesta tela)'});
  i.onchange = () => {
    const txt = String(i.value).replace(',', '.').trim(), v = Number(txt);
    const alvo = RAW.filter(x => x.conta === r.conta && x.pedido === r.pedido && x.mlb === r.mlb && (x.sku || '') === (r.sku || ''));
    if (!alvo.length) { desenhar(); return; }
    if (txt !== '' && !(Number.isFinite(v) && v >= 0)) { mensagem('Digite um frete válido (zero ou mais).', 'erro'); desenhar(); return; }
    for (const x of alvo) {
      if (txt === '' || (x.frete_editado === '1' && v === x.frete_orig)) { if (x.frete_editado === '1') { x.frete = x.frete_orig; } delete x.frete_orig; delete x.frete_editado; continue; }   // vazio = volta ao frete do ML
      if (x.frete_editado !== '1') { x.frete_orig = x.frete === undefined ? null : x.frete; x.frete_editado = '1'; }
      x.frete = v;
    }
    mensagem(''); recalcular().then(() => { INFO = {}; desenhar(); }).catch(e => mensagem(e.message, 'erro'));
  };
  return i;
}

// ---------- controle das etiquetas (aba "Etiquetas" da planilha) ----------
let ETQ = {}, ETQ_VISTOS = new Set(), ETQ_ERRO = '';
const chaveEtq = r => r.conta + '|' + r.pedido;
function celulaEtiqueta(r){
  const e = ETQ[chaveEtq(r)];
  if (e) return el('span', {title: e.data ? 'Marcado em ' + e.data : ''}, el('span', {class: 'tag ' + (e.situacao === 'GERADA' ? 'v-dentro' : 'v-abaixo')}, e.situacao === 'GERADA' ? 'Gerada' : 'Cancelada'), e.data ? el('div', {class:'mlbs'}, e.data) : '');
  return el('span', {class:'mlbs', title: ETQ_ERRO || 'Ainda não marcada como gerada'}, ETQ_ERRO ? '?' : '—');
}
async function carregarEtiquetas(){
  const por = {};
  for (const r of RAW) { const k = chaveEtq(r); if (!ETQ_VISTOS.has(k)) (por[r.conta] = por[r.conta] || new Set()).add(r.pedido); }
  const versao = VERSAO;
  try {
    for (const [conta, set] of Object.entries(por)) {
      const lista = [...set];
      for (let i = 0; i < lista.length; i += 500) {
        const lote = lista.slice(i, i + 500);
        const d = await comTentativas(() => json('/api/vendas/etiquetas-ler', {conta, pedidos: lote}));
        if (versao !== VERSAO) return;
        for (const p of lote) ETQ_VISTOS.add(conta + '|' + p);
        for (const [p, v] of Object.entries(d.etiquetas || {})) ETQ[conta + '|' + p] = v;
      }
    }
    ETQ_ERRO = '';
  } catch (e) { ETQ_ERRO = 'Controle de etiquetas indisponível: ' + e.message; }
  if (versao === VERSAO) desenhar();
}
function vendasDeEtiqueta(){
  const por = new Map();
  for (const r of LINHAS) if (SEL.has(r._i)) {
    const k = chaveEtq(r), x = por.get(k) || {conta: r.conta, pedido: r.pedido, envio_id: r.envio_id || '', skus: [], quantidade: 0};
    x.skus.push(r.sku || SEM_SKU); x.quantidade += Number(r.quantidade) || 0; por.set(k, x);
  }
  return [...por.values()].map(x => ({conta: x.conta, pedido: x.pedido, envio_id: x.envio_id, sku: [...new Set(x.skus)].join(' + '), quantidade: x.quantidade}));
}
async function marcarEtiqueta(situacao){
  const regs = vendasDeEtiqueta(); if (!regs.length) return;
  const rot = situacao === 'GERADA' ? 'gerada' : 'cancelada';
  mensagem('Anotando na planilha (' + regs.length + ' vendas)…', 'ok');
  try {
    for (let i = 0; i < regs.length; i += 200) await json('/api/vendas/etiquetas-marcar', {situacao, registros: regs.slice(i, i + 200)});
    const agora = new Date(), data = agora.toLocaleDateString('pt-BR') + ' ' + agora.toLocaleTimeString('pt-BR', {hour: '2-digit', minute: '2-digit'});
    for (const g of regs) { ETQ[g.conta + '|' + g.pedido] = {situacao, data}; ETQ_VISTOS.add(g.conta + '|' + g.pedido); }
    ETQ_ERRO = ''; mensagem('Etiqueta ' + rot + ' anotada na planilha para ' + regs.length + ' venda(s).', 'ok'); desenhar();
  } catch (e) { mensagem('Não anotei na planilha: ' + e.message, 'erro'); }
}
$('vEtqGerada').onclick = () => marcarEtiqueta('GERADA');
$('vEtqCancelada').onclick = () => marcarEtiqueta('CANCELADA');

// ---------- etiqueta de produção 60 x 40 ou 40 x 40 mm para impressora térmica Zebra (ZPL) ----------
const MAX_ITENS_ETQ = 6, FATOR_LARG = 0.55;     // largura de um caractere ≈ 0,55 × altura (a fonte da Zebra é estreita; o cálculo é conservador para o SKU nunca passar da borda)
function quebraSku(t){
  const meio = Math.floor(t.length / 2); let melhor = meio;
  for (let d = 0; d < Math.min(6, meio); d++) for (const p of [meio - d, meio + d]) if (p > 0 && p < t.length && /[_\- .]/.test(t[p - 1])) return [t.slice(0, p), t.slice(p)];
  return [t.slice(0, melhor), t.slice(melhor)];
}
function quebraEm3(t){                           // 3 pedaços parecidos, cortando de preferência no _ - espaço ou ponto
  const [a, resto] = (() => { const alvo = Math.round(t.length / 3); for (let d = 0; d < 6; d++) for (const p of [alvo - d, alvo + d]) if (p > 0 && p < t.length && /[_\- .]/.test(t[p - 1])) return [t.slice(0, p), t.slice(p)]; return [t.slice(0, alvo), t.slice(alvo)]; })();
  return [a, ...quebraSku(resto)];
}
function layoutEtiqueta(itens, dpi, larg = 60){  // 60 (padrão) ou 40 mm de largura × 40 mm de altura
  const dpmm = dpi / 25.4, W = Math.round(larg * dpmm), H = Math.round(40 * dpmm), m = Math.round(2 * dpmm), n = itens.length, usoW = W - 2 * m, usoH = H - 2 * m, ops = [];
  const ajusta = (txt, larg, hMax) => {            // maior altura de letra em que o SKU cabe em 1 linha; se ficar pequeno, tenta 2 linhas
    const h1 = Math.min(hMax, larg / (txt.length * FATOR_LARG));
    if (h1 >= hMax * 0.5 || txt.length <= 6) return {partes: [txt], h: Math.max(10, h1)};
    let melhor = {partes: [txt], h: h1};             // 2 ou 3 linhas, a que deixar a letra maior (SKU comprido ficava miúdo)
    for (const partes of [quebraSku(txt), quebraEm3(txt)]) {
      const h = Math.min(hMax / partes.length * 0.95, larg / (Math.max(...partes.map(p => p.length)) * FATOR_LARG));
      if (h > melhor.h * 1.05) melhor = {partes, h};
    }
    return {partes: melhor.partes, h: Math.max(10, melhor.h)};
  };
  const limpa = t => String(t);                    // vai como imagem: qualquer caractere pode aparecer
  const linhaProduto = (it, y0, bh, maxQ, fq) => {     // SKU à esquerda (1 ou 2 linhas) e a quantidade grande à direita
    const qt = 'x' + it.qtd;
    let hq = bh * fq; while (qt.length * hq * FATOR_LARG > usoW * maxQ) hq *= 0.92;
    const qW = Math.ceil(qt.length * hq * FATOR_LARG), disp = usoW - qW - m, a = ajusta(limpa(it.sku), disp, bh * 0.82);
    a.partes.forEach((t, k) => ops.push({t: 'texto', txt: t, x: m, y: y0 + (bh - a.h * a.partes.length) / 2 + k * a.h, h: a.h, w: a.h * 0.5, larg: disp}));
    ops.push({t: 'qtd', txt: qt, x: W - m - qW, y: y0 + (bh - hq) / 2, h: hq, w: hq * 0.5, larg: qW, alinha: 'R'});
  };
  if (n === 1 && larg === 40) {                     // quadrada: SKU em cima, na largura toda, e a quantidade enorme embaixo
    const it = itens[0], hSku = usoH * 0.5, a = ajusta(limpa(it.sku), usoW, hSku), qt = 'x' + it.qtd, hq = usoH * 0.42;
    a.partes.forEach((t, k) => ops.push({t: 'texto', txt: t, x: m, y: m + (hSku - a.h * a.partes.length) / 2 + k * a.h, h: a.h, w: a.h * 0.5, larg: usoW}));
    ops.push({t: 'qtd', txt: qt, x: m, y: m + usoH * 0.56, h: hq, w: hq * 0.5, larg: usoW, alinha: 'C'});
  } else if (n === 1) linhaProduto(itens[0], m, usoH, 0.3, 0.6);
  else {
    const bh = usoH / n;
    itens.forEach((it, i) => { linhaProduto(it, m + i * bh, bh, 0.26, 0.82); if (i > 0) ops.push({t: 'linha', x: m, y: m + i * bh, larg: usoW}); });
  }
  return {W, H, ops: ops.map(o => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, typeof v === 'number' ? Math.round(v) : v])))};
}
// A etiqueta é desenhada no navegador (1 ponto da tela = 1 ponto da Zebra) e vai para a impressora como IMAGEM (^GFA).
// Assim sai exatamente o que aparece na prévia, com qualquer caractere (acentos, Ç, símbolos): a fonte da Zebra não tem todos e simplesmente pulava os que não conhecia.
function canvasEtiqueta(itens, dpi, larg = 60){
  const {W, H, ops} = layoutEtiqueta(itens, dpi, larg), c = el('canvas', {width: W, height: H, class: 'etq-prev' + (larg === 40 ? ' etq-40' : '')}), x = c.getContext('2d');
  x.fillStyle = '#fff'; x.fillRect(0, 0, W, H); x.fillStyle = '#000'; x.textBaseline = 'top';
  for (const o of ops) {
    if (o.t === 'linha') x.fillRect(o.x, o.y, o.larg, 2);
    else { x.font = 'bold ' + o.h + 'px Arial Narrow, Arial'; const ali = o.t === 'qtd' ? (o.alinha || 'R') : 'L'; x.textAlign = ali === 'R' ? 'right' : (ali === 'C' ? 'center' : 'left'); x.fillText(o.txt, ali === 'R' ? o.x + o.larg : (ali === 'C' ? o.x + o.larg / 2 : o.x), o.y, o.larg); }
  }
  return c;
}
function zplDoCanvas(c){
  const W = c.width, H = c.height, bpl = Math.ceil(W / 8), px = c.getContext('2d').getImageData(0, 0, W, H).data, hex = [];
  for (let y = 0; y < H; y++) {
    let linha = '';
    for (let b = 0; b < bpl; b++) {
      let v = 0;
      for (let k = 0; k < 8; k++) { const xx = b * 8 + k; if (xx < W) { const i = (y * W + xx) * 4; if (px[i] + px[i + 1] + px[i + 2] < 384) v |= 128 >> k; } }   // ponto escuro = preto
      linha += v.toString(16).toUpperCase().padStart(2, '0');
    }
    hex.push(linha);
  }
  return '^XA^PW' + W + '^LL' + H + '^LH0,0\n^FO0,0^GFA,' + bpl * H + ',' + bpl * H + ',' + bpl + ',' + hex.join('\n') + '^FS\n^PQ1,0,1,N\n^XZ\n';
}
function etiquetasDosMarcados(){
  const por = new Map();
  for (const r of URGENTE ? [...LINHAS].sort(ordemUrgente) : LINHAS) if (SEL.has(r._i)) {      // as etiquetas saem na mesma ordem da lista
    const k = r.conta + '|' + (r.envio_id || r.pack_id || r.pedido), g = por.get(k) || new Map();
    const sku = r.sku || SEM_SKU; g.set(sku, (g.get(sku) || 0) + (Number(r.quantidade) || 0)); por.set(k, g);
  }
  const etqs = [];
  for (const g of por.values()) {
    const itens = [...g].map(([sku, qtd]) => ({sku, qtd}));
    for (let i = 0; i < itens.length; i += MAX_ITENS_ETQ) etqs.push(itens.slice(i, i + MAX_ITENS_ETQ));
  }
  return etqs;
}
let ZPL_ATUAL = '', ETQ_TELAS = [];
const tamanhoEtq = () => Number($('vEtqTam').value);
function desenharEtiquetas(){
  const dpi = Number($('vEtqDpi').value), etqs = etiquetasDosMarcados();
  const larg = tamanhoEtq(), telas = ETQ_TELAS = etqs.map(e => canvasEtiqueta(e, dpi, larg));
  ZPL_ATUAL = telas.map(zplDoCanvas).join('');
  $('vEtqRes').textContent = etqs.length + ' etiqueta(s) de ' + larg + ' × 40 mm para ' + SEL.size + ' venda(s) marcada(s).' + (etqs.some(e => e.length > 1) ? ' Vendas com mais de um produto saem numa etiqueta só, com o tamanho adaptado.' : '');
  $('vEtqPrev').replaceChildren(...telas);
}
const minimizarEtq = min => { $('vEtqCorpo').hidden = min; $('vEtqMin').textContent = min ? 'Mostrar' : 'Minimizar'; $('vEtqMin').title = min ? 'Mostrar as etiquetas de novo' : 'Esconder as etiquetas sem perder o que foi gerado'; };
$('vEtqMin').onclick = () => minimizarEtq(!$('vEtqCorpo').hidden);
$('vEtqX').onclick = () => { $('vPainelEtq').hidden = true; };
const abrirEtiquetas = larg => { if (!SEL.size) return; $('vEtqTam').value = String(larg); $('vPainelEtq').hidden = false; minimizarEtq(false); desenharEtiquetas(); $('vPainelEtq').scrollIntoView({behavior: 'smooth', block: 'center'}); };
$('vEtqGerar').onclick = () => abrirEtiquetas(60);
$('vEtqGerar40').onclick = () => abrirEtiquetas(40);
$('vEtqDpi').onchange = $('vEtqTam').onchange = desenharEtiquetas;
$('vEtqImprimir').onclick = () => imprimirTelas(ETQ_TELAS, 'imp-' + tamanhoEtq() + 'x40', 'Etiqueta de produção');
$('vEtqFechar').onclick = () => { $('vPainelEtq').hidden = true; };
$('vEtqBaixar').onclick = () => {
  const a = el('a', {href: URL.createObjectURL(new Blob([ZPL_ATUAL], {type: 'text/plain'})), download: 'etiquetas-' + tamanhoEtq() + 'x40-' + dataIso(new Date()) + '.zpl'});
  document.body.append(a); a.click(); a.remove();
};
$('vEtqCopiar').onclick = async () => { try { await navigator.clipboard.writeText(ZPL_ATUAL); mensagem('Código ZPL copiado. Cole no programa da Zebra ou no visualizador de ZPL.', 'ok'); } catch (e) { mensagem('Não consegui copiar. Use “Baixar arquivo .zpl”.', 'erro'); } };
$('vEtqMarcar').onclick = () => marcarEtiqueta('GERADA');
function linha(r){
  const cels = [];
  const sinal = v => v === null || v === undefined ? '' : (v < 0 ? 'n neg' : 'n pos');
  const info = infoDe(r);
  let precoAtual = r.preco_ml === null || r.preco_ml === undefined ? '—' : brl(r.preco_ml), precoNovo = '—';
  if (precisaPreco(r)) {
    if (info) {
      precoAtual = info.preco_atual !== undefined && info.preco_atual !== null ? brl(info.preco_atual) : '—';
      if (info.acao === 'subir') precoNovo = el('span', {class:'neg-claro', title: info.mensagem}, brl(info.preco_novo), el('div', {class:'mlbs'}, '+' + pct(info.variacao_pct) + ' → margem ' + pct(info.margem_nova)));
      else precoNovo = el('span', {class:'mlbs', title: info.mensagem}, info.acao === 'ok' ? 'já atinge a margem' : 'bloqueado: ' + info.mensagem);
    } else precoNovo = el('span', {class:'mlbs'}, PEND.has(chaveInfo(r)) ? 'calculando…' : '…');
  } else if (r.classe === 'sem_dados') precoNovo = el('span', {class:'mlbs'}, /custo|SKU/.test(r.pendencias || '') ? 'digite o custo' : 'falta: ' + (r.pendencias || 'dado'));
  const cb = el('input', {type:'checkbox', checked: SEL.has(r._i), title: 'Marcar esta venda (Excel, atualizar preço' + (selecionavel(r) ? ' — este anúncio pode ter o preço atualizado' : '') + (podeMarcar(r) ? ', lista “Não enviar”' : '') + ')'});
  cb.onchange = () => { if (cb.checked) SEL.add(r._i); else SEL.delete(r._i); desenhar(); };
  const ups = !UPS ? el('span', {class:'mlbs', title:'Cole a lista do UpSeller na caixa acima para conferir'}, '—') : (naUps(r) ? el('span', {class:'tag v-dentro'}, 'OK') : el('span', {class:'tag v-abaixo', title:'Este pedido não está na lista que você colou do UpSeller'}, 'não achei'));
  cels.push(
    el('td', {class:'chk'}, cb),
    el('td', {}, el('span', {class:'tag v-' + r.classe, title: r.pendencias ? 'Falta: ' + r.pendencias : (r.meta_origem === 'padrão' ? 'Usou a margem mínima padrão (produto sem margem na planilha)' : '')}, ROT[r.classe]),
      r.classe_venda ? el('div', {class:'mlbs', title: 'Soma dos ' + r.itens_venda + ' itens da venda (o frete é repartido entre eles, por isso o item sozinho engana)'}, 'Venda inteira: ' + ROT[r.classe_venda] + ' · ' + brl(r.lucro_venda) + ' (' + pct(r.margem_venda) + ')') : '',
      r.classe_item ? el('div', {class:'mlbs', title: 'Sozinho este item daria ' + ROT[r.classe_item] + ', mas a venda inteira fecha dentro da margem, então não é prejuízo.'}, 'Item sozinho: ' + ROT[r.classe_item]) : ''),
    DIRETO ? null : el('td', {}, ups),
    el('td', {}, celulaEtiqueta(r)),
    el('td', {class: 'n ' + (r.perda_tipo === 'prejuizo' ? 'neg' : '')}, r.perda ? el('span', {}, brl(r.perda), el('div', {class:'mlbs'}, r.perda_tipo === 'prejuizo' ? 'prejuízo' : 'deixou de ganhar')) : '—'),
    el('td', {}, r.conta), el('td', {}, el('span', {class:'pedido-n'}, r.pedido, botaoCopiar(r.pedido)), el('div', {class:'mlbs'}, r.data), soUps(r) ? el('div', {}, el('span', {class:'tag v-abaixo', title:'Este pedido está no UpSeller e a busca não o tinha trazido; foi buscado no Mercado Livre pelo número'}, 'só no UpSeller')) : ''),
    el('td', {}, r.envio_id ? el('span', {class:'pedido-n', title:'Número do envio'}, r.envio_id, botaoCopiar(r.envio_id)) : '—', dividida(r) ? el('div', {}, el('span', {class:'tag pacote', title:'O Mercado Livre dividiu esta venda em ' + r.pacotes + ' envios (uma etiqueta para cada). Veja a caixa "Vendas que o Mercado Livre dividiu em pacotes" acima.'}, 'Pacote ' + r.pacote_num + ' de ' + r.pacotes)) : '', r.pack_id && r.pack_id !== r.pedido ? el('div', {class:'mlbs', title:'Número da venda no Mercado Livre (carrinho)'}, 'venda ML ' + r.pack_id, botaoCopiar(r.pack_id)) : ''), el('td', {}, campoSku(r)),
    el('td', {}, el('span', {class:'tag e-' + r.grupo, title: r.status_envio ? r.status_envio + (r.substatus ? ' / ' + r.substatus : '') : ''}, r.status_rotulo || '—'), urgencia(r)),
    el('td', {}, r.mlb),
    el('td', {}, r.titulo.slice(0, 70), r.obs ? el('div', {class:'mlbs'}, r.obs) : ''),
    el('td', {class:'n'}, num(r.quantidade)), el('td', {class:'n'}, brl(r.venda)), el('td', {class:'n'}, brl(r.tarifa)), el('td', {class:'n'}, campoFrete(r)), el('td', {class:'n'}, brl(r.imposto)),
    el('td', {class:'n'}, campoEditavel(r, 'custo')), el('td', {class: sinal(r.lucro)}, brl(r.lucro)), el('td', {class: sinal(r.margem)}, pct(r.margem)),
    el('td', {class:'n'}, campoEditavel(r, 'meta')), el('td', {class:'n'}, precoAtual), el('td', {class:'n'}, precoNovo), el('td', {}, ENV[r.grupo] || r.grupo));
  return el('tr', {class: SEL.has(r._i) ? 'marcada' : ''}, ...cels);
}
$('vUpsConferir').onclick = async () => { UPS_CONTA = {}; PLANILHA = null; UPS_CANC = new Set(); UPS_MAE = {}; conferirUpseller(); await explicarFaltantes(); };
$('vUpsLimpar').onclick = () => { $('vUpsMotivosCx').hidden = true; $('vUpsMotivoTxt').textContent = ''; $('vUpsTexto').value = ''; UPS = null; UPF.clear(); UPS_FILTRO = 'todos'; UPS_FALTAM = []; $('vUpsRes').textContent = ''; desenhar(); };
$('vBusca').oninput = e => { busca = e.target.value; desenhar(); };
$('vExpira').onchange = () => desenhar();
$('vUrgente').onclick = () => {
  URGENTE = !URGENTE;
  const fora = URGENTE ? LINHAS.filter(r => SEL.has(r._i) && !podeDespachar(r)) : [];
  fora.forEach(r => SEL.delete(r._i));                 // nenhuma ação pega venda que saiu da lista
  if (URGENTE) sub = 'a_enviar';
  $('vPainelEtq').hidden = true;
  mensagem(URGENTE ? 'Mais atrasadas em cima. Ficaram de fora as que o Mercado Livre ainda não liberou para envio.' + (fora.length ? ' ' + fora.length + ' delas estavam marcadas e foram desmarcadas.' : '') : '', 'ok');
  desenhar();
};
$('vMarcarRuins').onclick = () => {
  const a = visiveis().filter(r => r.classe === 'abaixo' || r.classe === 'prejuizo'); a.forEach(r => SEL.add(r._i)); desenhar();
  mensagem(a.length + ' vendas marcadas para não enviar. Desmarque na lista as que quiser enviar mesmo assim.', 'ok');
};
$('vLimpar').onclick = () => { SEL.clear(); desenhar(); mensagem(''); };

// ---------- preço necessário (somente leitura, calculado aos poucos para as vendas da lista aberta) ----------
let calculando = false;
async function buscarPrecos(){
  if (calculando) return;
  const versao = VERSAO, imposto = parametros();
  const falta = new Map();
  for (const r of [...LINHAS].sort((x, y) => (daAba(y) ? 1 : 0) - (daAba(x) ? 1 : 0))) if (precisaPreco(r)) { const k = chaveInfo(r); if (!INFO[k] && !falta.has(k)) falta.set(k, r); }
  if (!falta.size) return;
  calculando = true;
  try {
    const porConta = {};
    for (const [k, r] of falta) { PEND.add(k); (porConta[r.conta] = porConta[r.conta] || []).push({k, mlb: r.mlb, custo: r.custo_unit, meta: r.meta, imposto_pct: r.imposto_pct}); }
    for (const conta of Object.keys(porConta)) {
      const lista = porConta[conta];
      for (let i = 0; i < lista.length; i += 6) {
        if (versao !== VERSAO) return;
        const lote = lista.slice(i, i + 6);
        try {
          const d = await comTentativas(() => json('/api/vendas/preco-alvo', {conta, parametros: imposto, itens: lote.map(x => ({mlb: x.mlb, custo: x.custo, meta: x.meta, imposto_pct: x.imposto_pct}))}), 2);
          if (versao !== VERSAO) return;
          for (const x of lote) { INFO[x.k] = d.resultados[x.mlb] || {acao: 'bloqueado', mensagem: 'sem resposta'}; PEND.delete(x.k); }
        } catch (e) {
          for (const x of lote) { INFO[x.k] = {acao: 'bloqueado', mensagem: e.message}; PEND.delete(x.k); }
        }
        redesenharLinhas();
      }
    }
  } finally { calculando = false; }
  if (versao === VERSAO) { const ainda = LINHAS.some(r => precisaPreco(r) && !INFO[chaveInfo(r)]); if (ainda) buscarPrecos(); }
}
function redesenharLinhas(){ if (!$('vResultado').hidden) desenhar(); }

// ---------- atualizar preço no Mercado Livre ----------
let ALVOS = [];
function alvosSelecionados(){
  const por = new Map();
  for (const r of LINHAS) {
    if (!SEL.has(r._i) || !selecionavel(r)) continue;
    const k = r.conta + '|' + r.mlb, i = infoDe(r), ant = por.get(k);
    if (!ant || r.meta > ant.meta) por.set(k, {conta: r.conta, mlb: r.mlb, sku: r.sku, custo: r.custo_unit, meta: r.meta, imposto_pct: r.imposto_pct, info: i, pedidos: ant ? ant.pedidos : []});
    por.get(k).pedidos.push(String(r.pedido));
  }
  return [...por.values()];
}
$('vPreco').onclick = () => {
  ALVOS = alvosSelecionados(); if (!ALVOS.length) return;
  $('vPrecoLista').replaceChildren(...ALVOS.map(a => el('tr', {}, el('td', {}, a.conta), el('td', {}, a.mlb), el('td', {}, a.sku || '—'), el('td', {class:'n'}, brl(a.info.preco_atual)), el('td', {class:'n neg-claro'}, brl(a.info.preco_novo)),
    el('td', {class:'n'}, '+' + pct(a.info.variacao_pct)), el('td', {class:'n'}, pct(a.info.margem_nova)))));
  $('vLiberarCx').hidden = !ALVOS.some(a => a.info.requer_liberacao); $('vLiberar').checked = false; $('vEntendi').checked = false; $('vPrecoOk').disabled = true;
  $('vPrecoRes').hidden = true; $('vPainelPreco').hidden = false; $('vPainelPreco').scrollIntoView({behavior:'smooth', block:'center'});
};
$('vEntendi').onchange = () => { $('vPrecoOk').disabled = !$('vEntendi').checked; };
$('vPrecoCancela').onclick = () => { $('vPainelPreco').hidden = true; };
$('vPrecoOk').onclick = async () => {
  const b = $('vPrecoOk'); b.disabled = true; $('vPrecoCancela').disabled = true;
  const res = $('vPrecoRes'); res.hidden = false; res.className = 'aviso'; res.textContent = 'Atualizando…';
  const linhasRes = []; let ok = 0;
  try {
    for (const conta of ['ML19', 'ML44', 'SHOPEE']) {
      const lista = ALVOS.filter(a => a.conta === conta);
      for (let i = 0; i < lista.length; i += 5) {
        const lote = lista.slice(i, i + 5);
        res.textContent = 'Atualizando ' + conta + ' (' + (i + lote.length) + ' de ' + lista.length + ')…';
        const d = await json('/api/vendas/preco-aplicar', {conta, confirmacao: CONFIRMACAO, parametros: parametros(), liberar_acima_limite: $('vLiberar').checked,
          itens: lote.map(a => ({mlb: a.mlb, sku: a.sku || '', pedidos: [...new Set(a.pedidos)].slice(0, 40), custo: a.custo, meta: a.meta, imposto_pct: a.imposto_pct, preco_atual_visto: a.info.preco_atual, preco_novo_visto: a.info.preco_novo}))});
        for (const r of d.resultados) RES[conta + '|' + r.mlb] = {status: r.status, mensagem: r.mensagem};
        for (const r of d.resultados) { linhasRes.push(conta + ' ' + r.mlb + ': ' + r.status + ' — ' + r.mensagem + (r.planilha ? ' (planilha de preços: ' + r.planilha + ')' : '') + (r.historico ? ' · ' + r.historico : '')); }
        ok += d.atualizados;
        for (const r of d.resultados) if (r.status === 'OK') for (const l of LINHAS) if (l.conta === conta && l.mlb === r.mlb) SEL.delete(l._i);
      }
    }
    res.className = 'aviso ' + (ok === ALVOS.length ? 'ok' : 'erro'); res.replaceChildren(el('b', {}, ok + ' de ' + ALVOS.length + ' preços atualizados.'), ...linhasRes.map(t => el('div', {}, t)));
  } catch (e) { res.className = 'aviso erro'; res.replaceChildren(el('b', {}, 'Parei: ' + e.message), ...linhasRes.map(t => el('div', {}, t))); }
  INFO = {}; $('vPrecoCancela').disabled = false; $('vPrecoCancela').textContent = 'Fechar'; desenhar();
};

// ---------- trocar SKU e pausar anúncios (escritas manuais; sempre com confirmação) ----------
const anunciosMarcados = () => {
  const por = new Map();
  for (const r of LINHAS) { const id = r.anuncio || r.mlb; if (SEL.has(r._i) && !por.has(r.conta + '|' + id)) por.set(r.conta + '|' + id, {conta: r.conta, mlb: id, sku: r.sku || '', titulo: r.titulo || ''}); }   // Shopee: o anúncio é o item_id (a linha é por variação)
  return [...por.values()];
};
let ALVOS_SKU = [], ALVOS_PAUSAR = [];
const emLotes = (lista, fn) => { const por = {}; for (const a of lista) (por[a.conta] = por[a.conta] || []).push(a); return Promise.all(Object.entries(por).map(async ([conta, l]) => { for (let i = 0; i < l.length; i += 10) await fn(conta, l.slice(i, i + 10)); })); };
let PREENCHE_SKU = {};
$('vSku').onclick = () => {                 // abre o painel com todos os anúncios marcados, já com o SKU que foi editado na linha
  const pre = {};
  for (const r of LINHAS) if (SEL.has(r._i) && skuEditado(r)) pre[r.conta + '|' + (r.anuncio || r.mlb) + '|' + (r.sku_orig === SEM_SKU ? '' : r.sku_orig)] = r.sku;
  abrirTrocaSku(anunciosMarcados(), pre);
};
async function abrirTrocaSku(marcados, pre){
  if (!marcados.length) return; PREENCHE_SKU = pre;
  $('vPainelPausar').hidden = true; $('vSkuEntendi').checked = false; $('vSkuOk').disabled = true; $('vSkuCancela').textContent = 'Cancelar';
  const res = $('vSkuRes'); res.hidden = false; res.className = 'aviso'; res.textContent = 'Lendo no Mercado Livre o SKU de cada variação…';
  $('vSkuLista').replaceChildren(); $('vPainelSku').hidden = false; $('vPainelSku').scrollIntoView({behavior: 'smooth', block: 'center'});
  ALVOS_SKU = [];
  try {
    await emLotes(marcados, async (conta, lote) => {
      const d = await json('/api/vendas/anuncios-skus', {conta, itens: lote.map(a => ({mlb: a.mlb}))});
      for (const a of d.anuncios) {
        const m = lote.find(x => x.mlb === a.mlb);
        if (a.erro) { ALVOS_SKU.push({conta, mlb: a.mlb, titulo: m.titulo, erro: a.erro}); continue; }
        for (const l of a.locais) { const campo = el('input', {type: 'text', maxLength: 100, placeholder: l.sku ? 'deixe vazio para não trocar' : 'digite o SKU'}); const p = PREENCHE_SKU[conta + '|' + a.mlb + '|' + (l.sku || '')]; if (p) campo.value = p; ALVOS_SKU.push({conta, mlb: a.mlb, titulo: a.titulo || m.titulo, variacao: l.variacao, nome: l.nome, sku: l.sku, campo}); }
      }
    });
    ALVOS_SKU.sort((x, y) => (x.conta + x.mlb).localeCompare(y.conta + y.mlb));
    $('vSkuLista').replaceChildren(...ALVOS_SKU.map(a => a.erro
      ? el('tr', {}, el('td', {}, a.conta), el('td', {}, a.mlb), el('td', {}, a.titulo.slice(0, 40)), el('td', {class: 'erro', colSpan: 3}, a.erro))
      : el('tr', {}, el('td', {}, a.conta), el('td', {}, a.mlb), el('td', {}, a.titulo.slice(0, 40) + (a.nome ? ' — ' + a.nome : '')), el('td', {}, a.sku || '(sem SKU)'), el('td', {}, a.campo))));
    res.hidden = true;
  } catch (e) { res.className = 'aviso erro'; res.textContent = 'Não consegui ler os anúncios: ' + e.message; }
}
$('vSkuEntendi').onchange = () => { $('vSkuOk').disabled = !$('vSkuEntendi').checked; };
$('vSkuCancela').onclick = () => { $('vPainelSku').hidden = true; };
$('vSkuOk').onclick = async () => {
  const lista = ALVOS_SKU.filter(a => !a.erro && a.campo.value.trim() && a.campo.value.trim() !== a.sku);
  const res = $('vSkuRes'); res.hidden = false;
  if (!lista.length) { res.className = 'aviso erro'; res.textContent = 'Digite o SKU novo em pelo menos uma linha.'; return; }
  $('vSkuOk').disabled = true; $('vSkuCancela').disabled = true; res.className = 'aviso'; res.textContent = 'Trocando…';
  const porAnuncio = new Map();
  for (const a of lista) { const k = a.conta + '|' + a.mlb; if (!porAnuncio.has(k)) porAnuncio.set(k, {conta: a.conta, mlb: a.mlb, trocas: []}); porAnuncio.get(k).trocas.push({variacao: a.variacao, sku_atual: a.sku, sku_novo: a.campo.value.trim()}); }
  const linhasRes = []; let ok = 0; const novos = {};
  try {
    await emLotes([...porAnuncio.values()], async (conta, lote) => {
      const d = await json('/api/vendas/sku-trocar', {conta, confirmacao: 'TROCAR_SKU', itens: lote.map(a => ({mlb: a.mlb, trocas: a.trocas}))});
      for (const r of d.resultados) {
        linhasRes.push(conta + ' ' + r.mlb + ': ' + r.status + ' — ' + r.mensagem);
        if (r.status === 'OK') { ok++; for (const t of lote.find(a => a.mlb === r.mlb).trocas) novos[conta + '|' + r.mlb + '|' + t.sku_atual] = t.sku_novo; }
      }
    });
    Object.assign(TROCADOS, novos);
    for (const x of RAW) { const id = x.anuncio || x.mlb, n = novos[x.conta + '|' + id + '|' + (x.sku || '')]; if (n) x.sku = n; if (x.sku_orig && novos[x.conta + '|' + id + '|' + (x.sku_orig === SEM_SKU ? '' : x.sku_orig)] === x.sku) delete x.sku_orig; }      // as vendas que usavam o SKU antigo passam a usar o novo
    const faltam = [...new Set(Object.values(novos))].filter(k => !CAD[k]);
    for (let i = 0; i < faltam.length; i += 100) Object.assign(CAD, (await json('/api/vendas/cadastro', {skus: faltam.slice(i, i + 100)})).cadastro);
    if (ok) { await recalcular(); INFO = {}; }
    res.className = 'aviso ' + (ok === porAnuncio.size ? 'ok' : 'erro'); res.replaceChildren(el('b', {}, ok + ' de ' + porAnuncio.size + ' anúncios com SKU trocado (' + lista.length + ' SKUs).' + (ok ? ' Custo e margem recalculados.' : '')), ...linhasRes.map(t => el('div', {}, t)));
  } catch (e) { res.className = 'aviso erro'; res.replaceChildren(el('b', {}, 'Parei: ' + e.message), ...linhasRes.map(t => el('div', {}, t))); }
  $('vSkuCancela').disabled = false; $('vSkuCancela').textContent = 'Fechar'; desenhar();
};
$('vPausar').onclick = () => {
  ALVOS_PAUSAR = anunciosMarcados(); if (!ALVOS_PAUSAR.length) return;
  $('vPausarLista').replaceChildren(...ALVOS_PAUSAR.map(a => el('tr', {}, el('td', {}, a.conta), el('td', {}, a.mlb), el('td', {}, a.titulo.slice(0, 60)), el('td', {}, a.sku || '—'))));
  $('vPausarEntendi').checked = false; $('vPausarOk').disabled = true; $('vPausarRes').hidden = true; $('vPausarCancela').textContent = 'Cancelar'; $('vPainelSku').hidden = true;
  $('vPainelPausar').hidden = false; $('vPainelPausar').scrollIntoView({behavior: 'smooth', block: 'center'});
};
$('vPausarEntendi').onchange = () => { $('vPausarOk').disabled = !$('vPausarEntendi').checked; };
$('vPausarCancela').onclick = () => { $('vPainelPausar').hidden = true; };
$('vPausarOk').onclick = async () => {
  $('vPausarOk').disabled = true; $('vPausarCancela').disabled = true;
  const res = $('vPausarRes'); res.hidden = false; res.className = 'aviso'; res.textContent = 'Pausando…';
  const linhasRes = []; let ok = 0;
  try {
    await emLotes(ALVOS_PAUSAR, async (conta, lote) => {
      const d = await json('/api/vendas/pausar', {conta, confirmacao: 'PAUSAR_ANUNCIOS', itens: lote.map(a => ({mlb: a.mlb}))});
      for (const r of d.resultados) { linhasRes.push(conta + ' ' + r.mlb + ': ' + r.status + ' — ' + r.mensagem); if (r.status === 'OK') ok++; }
    });
    res.className = 'aviso ' + (ok === ALVOS_PAUSAR.length ? 'ok' : 'erro'); res.replaceChildren(el('b', {}, ok + ' de ' + ALVOS_PAUSAR.length + ' anúncios pausados.'), ...linhasRes.map(t => el('div', {}, t)));
  } catch (e) { res.className = 'aviso erro'; res.replaceChildren(el('b', {}, 'Parei: ' + e.message), ...linhasRes.map(t => el('div', {}, t))); }
  $('vPausarCancela').disabled = false; $('vPausarCancela').textContent = 'Fechar';
};

// ---------- relatórios ----------
const corpoRelatorio = tipo => ({tipo, dia: DIA, periodo: PERIODO, parametros: parametros(),
  linhas: LINHAS.filter(r => daLoja(r) && (tipo !== 'selecionadas' || SEL.has(r._i))).map(r => ({conta: r.conta, pedido: r.pedido, data: r.data, mlb: r.mlb, sku: r.sku, titulo: r.titulo, grupo: r.grupo, logistica: r.logistica, status_envio: r.status_envio, substatus: r.substatus, status_rotulo: r.status_rotulo, obs: r.obs,
    meta_origem: r.meta_origem, quantidade: r.quantidade, venda: r.venda, tarifa: r.tarifa, frete: r.frete, custo_unit: r.custo_unit, meta: r.meta, nao_enviar: SEL.has(r._i) && podeMarcar(r)}))});
async function baixar(tipo, botao){
  botao.disabled = true;
  try {
    const resp = await fetch('/api/vendas/exportar', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(corpoRelatorio(tipo))});
    if (resp.status === 401) { location.href = '/login'; return; }
    if (!resp.ok) { let m = 'Erro ' + resp.status; try { m = (await resp.json()).error || m; } catch(e) {} throw new Error(m); }
    const blob = await resp.blob(), nome = (resp.headers.get('Content-Disposition') || '').match(/filename\*?=(?:UTF-8'')?"?([^";]+)/);
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = nome ? decodeURIComponent(nome[1]) : 'vendas.xlsx';
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    mensagem('Planilha baixada.', 'ok');
  } catch (err) { mensagem('Não consegui gerar a planilha: ' + err.message, 'erro'); }
  botao.disabled = false; desenhar();
}
$('vBaixarNao').onclick = () => baixar('nao_enviar', $('vBaixarNao'));
$('vBaixarDia').onclick = () => baixar('dia', $('vBaixarDia'));
$('vBaixarSel').onclick = () => baixar('selecionadas', $('vBaixarSel'));
$('vBaixarNeg').onclick = () => baixar('prejuizo', $('vBaixarNeg'));
if (DIRETO) {
  const buscarLista = prazo => { $('vPrazo').value = prazo; buscar(); };
  $('vAtrasadas').onclick = () => buscarLista($('vComHoje').checked ? 'hoje' : 'atrasadas');
  $('vProximos').onclick = () => buscarLista('proximos');
  $('vCopiaJa').onclick = () => atualizarSozinho(true);
  for (const ev of ['pointerdown', 'keydown', 'wheel']) document.addEventListener(ev, () => { ULTIMO_USO = Date.now(); }, {passive: true});
  setInterval(() => { if (!document.hidden && Date.now() - ULTIMO_USO < 30 * 60000) atualizarSozinho(); }, 15000);      // tela esquecida aberta não segura o servidor gratuito acordado
} else $('vEnviar').onclick = () => buscar();

// ---------- resumo do que ficou para fazer na mão ----------
function pendenciasManuais(){
  const vistos = new Map();
  for (const r of LINHAS) {
    if (!['prejuizo', 'abaixo', 'sem_dados'].includes(r.classe)) continue;
    const k = r.conta + '|' + r.mlb; if (vistos.has(k)) continue;
    const base = {conta: r.conta, mlb: r.mlb, sku: r.sku || '', produto: r.titulo, situacao: ROT[r.classe], preco_atual: null, preco_necessario: null};
    let item = null;
    if (r.classe === 'sem_dados') item = Object.assign(base, {tipo: 'Não calculado', motivo: 'Faltam dados: ' + (r.pendencias || '—') + '. Digite o que falta na linha ou ajuste o preço direto no Mercado Livre.'});
    else {
      const i = infoDe(r), res = RES[k];
      if (res && res.status === 'OK') continue;
      if (res) item = Object.assign(base, {tipo: 'Não atualizado', motivo: res.mensagem + ' Ajuste direto no Mercado Livre.', preco_atual: i && i.preco_atual, preco_necessario: i && i.preco_novo});
      else if (!r.custo_unit || r.imposto_pct === null || r.imposto_pct === undefined) item = Object.assign(base, {tipo: 'Não calculado', motivo: 'Falta custo ou imposto para calcular o preço. Digite na linha.'});
      else if (!i) item = Object.assign(base, {tipo: 'Não calculado', motivo: 'O preço necessário ainda está sendo calculado.'});
      else if (i.acao === 'bloqueado') item = Object.assign(base, {tipo: 'Não calculado', motivo: i.mensagem + ' Ajuste o preço direto no Mercado Livre.', preco_atual: i.preco_atual});
      else if (i.acao === 'subir') item = Object.assign(base, {tipo: 'Ainda não atualizado', motivo: 'Preço sugerido calculado. Marque e atualize na tela, ou ajuste direto no Mercado Livre.', preco_atual: i.preco_atual, preco_necessario: i.preco_novo});
      else continue;     // 'ok': o anúncio já atinge a margem, nada a fazer
    }
    vistos.set(k, item);
  }
  const ordemTipo = {'Não atualizado': 0, 'Não calculado': 1, 'Ainda não atualizado': 2};
  return [...vistos.values()].sort((a, b) => ordemTipo[a.tipo] - ordemTipo[b.tipo]);
}
let MANUAL = [];
function resumoManual(){
  MANUAL = pendenciasManuais();
  const c = {}; MANUAL.forEach(m => c[m.tipo] = (c[m.tipo] || 0) + 1);
  $('vManualTxt').textContent = MANUAL.length ? Object.entries(c).map(([k, n]) => n + ' ' + k.toLowerCase()).join(' · ') + '. Esses anúncios precisam de ajuste de preço direto no Mercado Livre (ou de um dado a mais aqui).' : 'Nada pendente: tudo que estava abaixo da margem já foi calculado e atualizado.';
  $('vManualCorpo').replaceChildren(...MANUAL.map(m => el('tr', {}, el('td', {}, el('span', {class: 'tag ' + (m.tipo === 'Não atualizado' ? 'v-prejuizo' : m.tipo === 'Não calculado' ? 'v-abaixo' : 'v-sem_dados')}, m.tipo)),
    el('td', {}, m.conta), el('td', {}, m.mlb), el('td', {}, m.sku || '—'), el('td', {}, m.produto.slice(0, 60)), el('td', {}, m.situacao), el('td', {class:'n'}, brl(m.preco_atual)), el('td', {class:'n'}, brl(m.preco_necessario)), el('td', {}, m.motivo))));
  $('vManualBaixar').disabled = !MANUAL.length;
}
$('vManualBaixar').onclick = async () => {
  const b = $('vManualBaixar'); b.disabled = true;
  try {
    const resp = await fetch('/api/vendas/exportar-manual', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({periodo: PERIODO, itens: MANUAL})});
    if (resp.status === 401) { location.href = '/login'; return; }
    if (!resp.ok) { let m = 'Erro ' + resp.status; try { m = (await resp.json()).error || m; } catch(e) {} throw new Error(m); }
    const blob = await resp.blob(), a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'fazer_na_mao.xlsx';
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  } catch (e) { mensagem('Não consegui gerar o resumo: ' + e.message, 'erro'); }
  b.disabled = !MANUAL.length;
};

// ---------- vendas que o Mercado Livre dividiu em mais de um pacote (envio) ----------
// Aviso ao comprador (mensagem pós-venda, uma vez por venda: a conversa do ML é o registro) e etiqueta 10 x 15 "Pacote X de N" para cada caixa.
let DIV = new Map(), DIV_SEL = new Set(), DIV_SO = false, DIV_ENVIANDO = false;
const DIV_CFG = $('vDivCfg').dataset, DIV_AUTO = DIV_CFG.auto === '1', DIV_LOTE = 10;
const dividida = r => Number(r.pacotes) > 1 && (r.conta === 'ML19' || r.conta === 'ML44') && !!r.pack_id;
const textoAviso = n => DIV_CFG.modelo.replace(/\{n\}/g, n);
const DIV_ROT = {enviado: ['Já avisado', 'v-dentro'], pode: ['Ainda não avisado', 'v-abaixo'], bloqueado: ['ML não deixa enviar agora', 'v-prejuizo'], erro: ['Não conferido', 'v-sem_dados'], lendo: ['conferindo…', 'v-sem_dados']};

function montarDivididas(){
  const novo = new Map();
  for (const r of LINHAS) if (dividida(r)) {
    const k = r.conta + '|' + r.pack_id, antigo = DIV.get(k);
    const d = novo.get(k) || {k, conta: r.conta, pack: r.pack_id, n: Number(r.pacotes), envios: String(r.envios_venda || '').split(',').filter(Boolean), itens: {}, estado: antigo ? antigo.estado : 'lendo', msg: antigo ? antigo.msg : ''};
    d.n = Math.max(d.n, Number(r.pacotes));
    const e = r.envio_id || ('pacote ' + r.pacote_num);
    (d.itens[e] = d.itens[e] || []).push({sku: r.sku || SEM_SKU, qtd: Number(r.quantidade) || 0, titulo: r.titulo || ''});
    novo.set(k, d);
  }
  DIV = novo;
}
function desenharDivididas(){
  montarDivididas();
  const cx = $('vDivCaixa'); cx.hidden = !DIV.size; if (!DIV.size) return;
  const lista = [...DIV.values()];
  $('vDivLista').replaceChildren(...lista.map(d => {
    const cb = el('input', {type: 'checkbox', checked: DIV_SEL.has(d.k)}); cb.onchange = () => { if (cb.checked) DIV_SEL.add(d.k); else DIV_SEL.delete(d.k); desenharDivididas(); };
    const [rot, cls] = DIV_ROT[d.estado] || DIV_ROT.erro;
    const prods = Object.entries(d.itens).map(([e, its]) => el('div', {class: 'mlbs'}, (d.envios.indexOf(e) >= 0 ? 'Pacote ' + (d.envios.indexOf(e) + 1) : e) + ': ' + its.map(i => i.sku + ' x' + i.qtd).join(', ')));
    return el('tr', {}, el('td', {class: 'chk'}, cb), el('td', {}, d.conta), el('td', {}, el('span', {class: 'pedido-n'}, d.pack, botaoCopiar(d.pack))), el('td', {}, el('span', {class: 'tag pacote'}, d.n + ' pacotes')),
      el('td', {}, ...d.envios.map((e, i) => el('div', {class: 'mlbs'}, (i + 1) + ': ' + e))), el('td', {}, ...prods),
      el('td', {}, el('span', {class: 'tag ' + cls, title: d.msg}, rot), d.msg && d.estado !== 'pode' ? el('div', {class: 'mlbs'}, d.msg) : ''));
  }));
  const marcadas = lista.filter(d => DIV_SEL.has(d.k)), podem = marcadas.filter(d => d.estado === 'pode');
  $('vDivTodos').checked = lista.every(d => DIV_SEL.has(d.k));
  $('vDivTexto').textContent = textoAviso(lista[0].n);
  $('vDivAvisar').disabled = DIV_ENVIANDO || !podem.length || !$('vDivEntendi').checked;
  $('vDivAvisar').textContent = 'Enviar aviso às marcadas (' + podem.length + ')';
  $('vDivEtq').disabled = !marcadas.length; $('vDivEtq').textContent = 'Etiquetas 10×15 de aviso (' + marcadas.reduce((t, d) => t + d.n, 0) + ')';
  $('vDivFiltrar').textContent = DIV_SO ? 'Mostrar todas as vendas na lista' : 'Mostrar só estas vendas na lista';
  $('vDivAuto').textContent = DIV_AUTO ? 'Envio automático LIGADO: ao terminar a busca, o aviso vai sozinho para as vendas ainda não avisadas.' : 'Envio automático desligado: confira a mensagem, marque "Entendo" e clique em "Enviar aviso". (Para ligar o automático: variável EXP_AVISO_PACOTES_AUTO=1 no Render.)';
}
function divMsg(t, tipo){ const m = $('vDivRes'); m.textContent = t || ''; m.hidden = !t; m.className = 'aviso' + (tipo ? ' ' + tipo : ''); }
async function lerEstadosDivididas(){
  const versao = VERSAO, lista = [...DIV.values()];
  for (let i = 0; i < lista.length; i += DIV_LOTE) {
    const lote = lista.slice(i, i + DIV_LOTE);
    try {
      const d = await comTentativas(() => json('/api/vendas/divididas-estado', {vendas: lote.map(x => ({conta: x.conta, pack: x.pack}))}));
      if (versao !== VERSAO) return;
      for (const e of d.estados) { const x = DIV.get(e.conta + '|' + e.pack); if (x) { x.estado = e.estado; x.msg = e.mensagem; } }
    } catch (e) { if (versao !== VERSAO) return; for (const x of lote) { x.estado = 'erro'; x.msg = e.message; } }
    desenharDivididas();
  }
}
async function avisarDivididas(lista, automatico){
  if (DIV_ENVIANDO || !lista.length) return;
  DIV_ENVIANDO = true; desenharDivididas();
  const versao = VERSAO, res = [];
  divMsg('Enviando o aviso para ' + lista.length + ' venda(s)…', 'ok');
  try {
    for (let i = 0; i < lista.length; i += DIV_LOTE) {
      const lote = lista.slice(i, i + DIV_LOTE);
      const d = await json('/api/vendas/divididas-avisar', {confirmacao: DIV_CFG.confirmacao, automatico, vendas: lote.map(x => ({conta: x.conta, pack: x.pack}))});   // sem tentar de novo sozinho
      if (versao !== VERSAO) return;
      for (const r of d.resultados) {
        res.push(r); const x = DIV.get(r.conta + '|' + r.pack); if (!x) continue;
        if (r.status === 'OK' || /já tinha sido enviado/.test(r.mensagem)) { x.estado = 'enviado'; x.msg = r.mensagem; }
        else if (r.status === 'NAO_CONFIRMADO') { x.estado = 'erro'; x.msg = r.mensagem; }
        else { x.msg = r.mensagem; if (r.status === 'ERRO') x.estado = 'erro'; }
      }
      desenharDivididas();
    }
    const ok = res.filter(r => r.status === 'OK').length, outros = res.filter(r => r.status !== 'OK');
    divMsg((automatico ? 'Envio automático: ' : '') + ok + ' aviso(s) enviado(s) e conferido(s).' + (outros.length ? ' ' + outros.map(r => r.pack + ': ' + r.mensagem).join(' · ') : ''), outros.some(r => r.status !== 'PULADO') ? 'erro' : 'ok');
  } catch (e) { divMsg('Parei o envio: ' + e.message + ' Busque de novo para ver quais já foram avisadas antes de tentar outra vez.', 'erro'); }
  DIV_ENVIANDO = false; $('vDivEntendi').checked = false; desenharDivididas();
}
async function iniciarDivididas(podeAvisar){
  montarDivididas();
  DIV_SEL = new Set(DIV.keys());
  desenharDivididas(); if (!DIV.size) return;
  await lerEstadosDivididas();
  desenharDivididas();
  if (DIV_AUTO && podeAvisar) await avisarDivididas([...DIV.values()].filter(d => d.estado === 'pode'), true);
}
$('vDivTodos').onchange = e => { for (const k of DIV.keys()) { if (e.target.checked) DIV_SEL.add(k); else DIV_SEL.delete(k); } desenharDivididas(); };
$('vDivEntendi').onchange = desenharDivididas;
$('vDivAvisar').onclick = () => { if ($('vDivEntendi').checked) avisarDivididas([...DIV.values()].filter(d => DIV_SEL.has(d.k) && d.estado === 'pode'), false); };
$('vDivFiltrar').onclick = () => { DIV_SO = !DIV_SO; desenhar(); };

// etiqueta de aviso 10 x 15 cm (mesmo tamanho da etiqueta do ML): desenhada no navegador e enviada à Zebra como imagem (zplDoCanvas)
function quebraLinhas(x, texto, larg){
  const linhas = []; let atual = '';
  for (const p of String(texto).split(/\s+/).filter(Boolean)) {
    const t = atual ? atual + ' ' + p : p;
    if (x.measureText(t).width <= larg || !atual) atual = t; else { linhas.push(atual); atual = p; }
  }
  if (atual) linhas.push(atual);
  return linhas;
}
function canvasAviso(d, i, dpi){
  const mm = dpi / 25.4, W = Math.round(100 * mm), H = Math.round(150 * mm), m = Math.round(5 * mm), uso = W - 2 * m;
  const c = el('canvas', {width: W, height: H, class: 'etq-aviso'}), x = c.getContext('2d');
  x.fillStyle = '#fff'; x.fillRect(0, 0, W, H); x.fillStyle = '#000'; x.textBaseline = 'top'; x.textAlign = 'left';
  let y = m;
  const fonte = (h, peso) => { x.font = (peso || 'bold') + ' ' + Math.round(h) + 'px Arial, Helvetica, sans-serif'; };
  const bloco = (texto, h, peso, centro) => { fonte(h, peso); for (const l of quebraLinhas(x, texto, uso)) { x.textAlign = centro ? 'center' : 'left'; x.fillText(l, centro ? W / 2 : m, y, uso); y += h * 1.18; } x.textAlign = 'left'; };
  const faixa = Math.round(12 * mm);                                     // faixa preta com "ATENÇÃO"
  x.fillRect(0, 0, W, faixa + m); x.fillStyle = '#fff'; fonte(faixa * 0.8); x.textAlign = 'center'; x.fillText('ATENÇÃO', W / 2, m * 0.6, uso); x.fillStyle = '#000';
  y = faixa + m * 1.8;
  { const t = 'PACOTE ' + (i + 1) + ' DE ' + d.n; let h = 16 * mm; fonte(h); while (x.measureText(t).width > uso && h > 8 * mm) { h *= 0.95; fonte(h); } bloco(t, h, 'bold', true); }   // uma linha, o maior possível
  y += 2 * mm;
  bloco('Esta compra foi dividida pelo Mercado Livre em ' + d.n + ' pacotes.', 6 * mm, 'bold', true);
  y += 3 * mm; x.fillRect(m, y, uso, Math.max(2, Math.round(0.5 * mm))); y += 4 * mm;
  bloco('Os pacotes podem chegar em dias diferentes. Aguarde a chegada de TODOS.', 5.2 * mm, 'normal');
  y += 2 * mm;
  bloco('Se algo estiver errado, envie pelo Mercado Livre fotos de TODOS os pacotes mostrando o problema.', 5.2 * mm, 'normal');
  y += 3 * mm; x.fillRect(m, y, uso, Math.max(2, Math.round(0.5 * mm))); y += 4 * mm;
  const envio = d.envios[i] || '';
  bloco('Venda ML: ' + d.pack, 4.2 * mm, 'bold');
  if (envio) bloco('Envio: ' + envio, 4.2 * mm, 'bold');
  const its = d.itens[envio];
  if (its && its.length) {
    y += 1.5 * mm; bloco('Neste pacote:', 4 * mm, 'bold');
    const fim = H - m;
    for (const it of its) { if (y + 4 * mm * 1.18 > fim) { bloco('…', 4 * mm, 'normal'); break; } bloco(it.sku + '  x' + it.qtd, 4 * mm, 'normal'); }
  }
  return c;
}
let AVISO_TELAS = [];
function desenharAvisos(){
  const dpi = Number($('vAvisoDpi').value), lista = [...DIV.values()].filter(d => DIV_SEL.has(d.k));
  AVISO_TELAS = [];
  for (const d of lista) for (let i = 0; i < d.n; i++) AVISO_TELAS.push(canvasAviso(d, i, dpi));
  $('vAvisoRes').textContent = AVISO_TELAS.length + ' etiqueta(s) de 10 × 15 cm para ' + lista.length + ' venda(s).';
  $('vAvisoPrev').replaceChildren(...AVISO_TELAS);
}
$('vDivEtq').onclick = () => { $('vPainelAviso').hidden = false; desenharAvisos(); $('vPainelAviso').scrollIntoView({behavior: 'smooth', block: 'center'}); };
$('vAvisoDpi').onchange = desenharAvisos;
$('vAvisoX').onclick = $('vAvisoFechar').onclick = () => { $('vPainelAviso').hidden = true; };
$('vAvisoBaixar').onclick = () => {
  const a = el('a', {href: URL.createObjectURL(new Blob([AVISO_TELAS.map(zplDoCanvas).join('')], {type: 'text/plain'})), download: 'aviso-pacotes-10x15-' + dataIso(new Date()) + '.zpl'});
  document.body.append(a); a.click(); a.remove();
};
$('vAvisoCopiar').onclick = async () => { try { await navigator.clipboard.writeText(AVISO_TELAS.map(zplDoCanvas).join('')); mensagem('Código ZPL das etiquetas de aviso copiado.', 'ok'); } catch (e) { mensagem('Não consegui copiar. Use “Baixar arquivo .zpl”.', 'erro'); } };
// impressão pelo navegador: uma imagem por página, no tamanho da classe (@page em app.css)
function imprimirTelas(telas, classe, alt){
  let imp = $('vAvisoImp'); if (!imp) { imp = el('div', {id: 'vAvisoImp'}); document.body.append(imp); }
  imp.className = classe;
  imp.replaceChildren(...telas.map(c => el('img', {src: c.toDataURL('image/png'), alt})));
  document.body.classList.add('imprimindo-aviso');
  const fim = () => { document.body.classList.remove('imprimindo-aviso'); window.removeEventListener('afterprint', fim); };
  window.addEventListener('afterprint', fim);
  setTimeout(() => window.print(), 50);
}
$('vAvisoImprimir').onclick = () => imprimirTelas(AVISO_TELAS, '', 'Etiqueta de aviso');
if (DIRETO) { $('vPrazo').value = 'atrasadas'; buscar(true); }      // a tela já abre com a lista pronta (no fim do arquivo: usa variáveis de todos os blocos)
