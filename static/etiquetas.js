"use strict";
// Aba Etiquetas UpSeller: anexa o PDF do UpSeller, busca conta/venda no ML (só leitura) e baixa o PDF reformatado.
const $ = id => document.getElementById(id);
const el = (tag, props, ...filhos) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) { if (k === 'class') e.className = v; else e[k] = v; }
  for (const f of filhos) if (f !== null && f !== undefined) e.append(f instanceof Node ? f : String(f));
  return e;
};
const ELISSON = $('eRaiz') && $('eRaiz').dataset.elisson === '1', API_GERAR = ELISSON ? '/api/etiquetas-elisson/gerar' : '/api/etiquetas/gerar', ABA = ELISSON ? 'Etiquetas Elisson' : 'Etiquetas geradas';
const LOTE_ML = 20, LOTE_SHOPEE = 50, CHAVE_HORA = 'exp_etq_hora';
let AVISO_ML = '', AVISO_SHOPEE = '', ARQ = null, ETQS = [], EXTRAS = {}, OCUPADO = false;
let MANUAIS = {}, COPIAS = [];   // Elisson: SKU digitado à mão {pagina: {itens, quem}} e páginas repetidas no mesmo PDF
let AUT = null, PULAR = [];     // autorização de reimpressão (nome + motivo) ou páginas a pular ("só as novas"); valem para UMA geração

function mensagem(texto, tipo){ const m = $('eMsg'); m.textContent = texto || ''; m.hidden = !texto; m.className = 'aviso' + (tipo ? ' ' + tipo : ''); }
function progresso(texto, pct){
  $('eProg').hidden = texto === null; if (texto === null) return;
  $('eBarra').style.width = Math.max(2, Math.min(100, pct || 0)) + '%'; $('eProgTxt').textContent = texto;
}
async function resposta(r){
  if (r.status === 401) { location.href = '/login'; throw new Error('Sessão expirada'); }
  let d = null; try { d = await r.json(); } catch(e) {}
  if (!r.ok || !d || d.ok === false) throw new Error((d && d.error) || ('Erro ' + r.status + '. O servidor pode estar acordando; tente de novo em 1 minuto.'));
  return d;
}
async function json(url, corpo){
  return resposta(await fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(corpo)}));
}
function formulario(extra){
  const fd = new FormData(); fd.append('arquivo', ARQ);
  if (ELISSON) { fd.append('prefixo', 'elisson'); fd.append('manuais', JSON.stringify(MANUAIS)); }
  for (const [k, v] of Object.entries(extra || {})) fd.append(k, v);
  return fd;
}

// ---------- hora da coleta (lembrada só neste navegador) ----------
try { $('eHora').value = localStorage.getItem(CHAVE_HORA) || ''; } catch (e) {}
$('eHora').onchange = () => { try { localStorage.setItem(CHAVE_HORA, $('eHora').value); } catch (e) {} };

// ---------- arquivo ----------
function escolher(f){
  if (!f || OCUPADO) return;
  if (!/\.pdf$/i.test(f.name) && f.type !== 'application/pdf') { mensagem('Escolha o PDF de etiquetas do UpSeller (arquivo .pdf).', 'erro'); return; }
  ARQ = f; $('eTxt').textContent = '✓ ' + f.name; $('eSoltar').classList.add('ok');
  processar();
}
$('eArq').onchange = e => { escolher(e.target.files[0]); e.target.value = ''; };
const alvo = $('eSoltar');
['dragenter', 'dragover'].forEach(ev => alvo.addEventListener(ev, e => { e.preventDefault(); alvo.classList.add('sobre'); }));
['dragleave', 'drop'].forEach(ev => alvo.addEventListener(ev, e => { e.preventDefault(); alvo.classList.remove('sobre'); }));
alvo.addEventListener('drop', e => escolher(e.dataTransfer.files[0]));

// ---------- fluxo: ler -> Shopee (SKU) -> Mercado Livre -> gerar ----------
async function processar(){
  OCUPADO = true; $('eResultado').hidden = true; mensagem(''); ETQS = []; EXTRAS = {}; AVISO_ML = ''; AVISO_SHOPEE = ''; AUT = null; PULAR = []; MANUAIS = {}; COPIAS = []; $('eAut').hidden = true;
  if (ELISSON) $('eFalta').hidden = true;
  try {
    progresso('Lendo as etiquetas do PDF…', 5);
    const d = await resposta(await fetch('/api/etiquetas/ler', {method: 'POST', body: formulario()}));
    ETQS = d.etiquetas; COPIAS = d.copias || [];
    desenhar(d.resumo);
    if (ELISSON) {                 // as vendas são das contas dele: as nossas não enxergam, então não consulta nada
      mostrarFalta();
      if (ETQS.length && ETQS.every(e => e.falta_sku)) { progresso(null); mensagem('Nenhuma etiqueta foi gerada: todas estão sem o SKU certo. Veja o quadro abaixo.', 'erro'); return; }
    } else { await buscarShopee(); await buscarMl(); }
    await gerar();
  } catch (e) {
    progresso(null); mensagem(e.message, 'erro');
  } finally { OCUPADO = false; }
}

// A etiqueta padrão da Shopee não traz o SKU: busca os produtos pelo nº do pedido e relê a lista já na ordem certa.
async function buscarShopee(){
  const semItens = ETQS.filter(e => e.plataforma === 'SHOPEE' && !e.itens.length);
  const pedidos = [...new Set(semItens.map(e => e.pedido).filter(Boolean))];
  if (!pedidos.length) return;
  const porPedido = {};
  for (let i = 0; i < pedidos.length; i += LOTE_SHOPEE) {
    progresso('Buscando os SKUs na Shopee… ' + i + ' de ' + pedidos.length, 8);
    let erro = null;
    for (let n = 0; n < 3; n++) {
      try { for (const x of (await json('/api/etiquetas/shopee', {pedidos: pedidos.slice(i, i + LOTE_SHOPEE)})).info) porPedido[x.pedido] = x; erro = null; break; }
      catch (e) { erro = e; await new Promise(r => setTimeout(r, 1500 * (n + 1))); }
    }
    if (erro) { AVISO_SHOPEE = 'Não consegui buscar os SKUs na Shopee: ' + erro.message; break; }
  }
  for (const e of semItens) { const x = porPedido[e.pedido]; if (x) EXTRAS[e.pagina] = {itens: x.itens, coleta_dt: x.coleta_dt}; }
  const d = await resposta(await fetch('/api/etiquetas/ler', {method: 'POST', body: formulario({extras: JSON.stringify(EXTRAS)})}));
  ETQS = d.etiquetas;
  for (const e of ETQS) { const x = e.plataforma === 'SHOPEE' && EXTRAS[e.pagina] ? porPedido[e.pedido] : null; if (x) { e.coleta_dt = x.coleta_dt; e.erro_shopee = x.erro; } }
  const comErro = Object.values(porPedido).filter(x => x.erro);
  if (comErro.length) AVISO_SHOPEE = (AVISO_SHOPEE + ' Shopee: ' + comErro.map(x => x.pedido + ' (' + x.erro + ')').join(' · ') + '.').trim();
  desenhar(d.resumo);
}

async function buscarMl(){
  const envios = [...new Set(ETQS.filter(e => e.envio && (e.plataforma === 'ML' || !e.plataforma)).map(e => e.envio))];
  if (!envios.length) return;
  const lotes = []; for (let i = 0; i < envios.length; i += LOTE_ML) lotes.push(envios.slice(i, i + LOTE_ML));
  const porEnvio = {}, avisos = new Set();
  let feitos = 0;
  for (const lote of lotes) {
    progresso('Buscando conta e nº da venda no Mercado Livre… ' + feitos + ' de ' + envios.length, 10 + 60 * feitos / envios.length);
    try {
      const contas = {}; for (const e of ETQS) if (lote.includes(e.envio) && e.conta) contas[e.envio] = e.conta;
      const d = await json('/api/etiquetas/ml', {envios: lote, contas});
      for (const i of d.info) porEnvio[i.envio] = i;
      (d.avisos || []).forEach(a => avisos.add(a));
    } catch (e) { avisos.add('Mercado Livre: ' + e.message); break; }
    feitos += lote.length;
  }
  for (const e of ETQS) {
    const i = porEnvio[e.envio];
    if (!i) continue;
    if (i.conta) { e.conta = i.conta; e.plataforma = 'ML'; }
    if (i.venda) e.pedido = i.venda;
    e.coleta_dt = i.coleta_dt || '';
    e.erro_ml = i.erro || '';
    e.cancelada = i.situacao === 'cancelada';
    EXTRAS[e.pagina] = {conta: i.conta || '', pedido: i.venda || '', coleta_dt: i.coleta_dt || ''};
    // PDF do UpSeller sem SKU: o servidor completa com o SKU do pedido no ML (só pedido de 1 produto, mesma quantidade)
    const novo = (i.itens || [])[0], atual = e.itens.length === 1 ? e.itens[0] : null;
    if (novo && i.itens.length === 1 && (!e.itens.length || (atual && !atual.sku_original && atual.qtd === novo.qtd))) {
      EXTRAS[e.pagina].itens = i.itens;
      e.itens = [{sku_original: novo.sku, sku: novo.sku, variacao: atual ? atual.variacao : novo.variacao, descricao: novo.descricao, qtd: novo.qtd}];
      e.sku_do_ml = true;
    }
  }
  const semConta = ETQS.filter(e => e.envio && e.plataforma === 'ML' && !e.pedido).length;
  desenhar();
  AVISO_ML = ([...avisos].join(' ') + (semConta ? ' ' + semConta + ' etiqueta(s) do ML ficaram sem o nº do pedido (saem com o nº do envio; veja o motivo na coluna Pedido).' : '')).trim();
}

const ARQUIVOS = {envio: {url: null, nome: ''}, conf: {url: null, nome: ''}};
function agora(){   // data e hora da impressão: a mesma nos dois arquivos
  const d = new Date(), z = n => String(n).padStart(2, '0');
  return z(d.getDate()) + '/' + z(d.getMonth() + 1) + '/' + d.getFullYear() + ' ' + z(d.getHours()) + ':' + z(d.getMinutes());
}
class JaGeradas extends Error { constructor(d){ super(d.error); this.dados = d; } }
async function baixarPdf(rota, chave, padrao, impresso){
  const campos = {extras: JSON.stringify(EXTRAS), hora: $('eHora').value || '', impresso, pular: JSON.stringify(PULAR)};
  if (AUT) { campos.autorizado_por = AUT.nome; campos.motivo = AUT.motivo; if (ELISSON || REIMPRESSAS) campos.reimpressao = '1'; if (ELISSON) campos.reimpresso_por = AUT.resp; }
  const r = await fetch(rota, {method: 'POST', body: formulario(campos)});
  if (r.status === 409) { let d = null; try { d = await r.json(); } catch (e) {} if (d && d.repetidas) throw new JaGeradas(d); }
  if (!r.ok || !(r.headers.get('Content-Type') || '').includes('pdf')) await resposta(r);
  if (chave === 'envio') { REIMPRESSAS = Number(r.headers.get('X-Etiquetas-Reimpressas') || 0); MANTAS = Number(r.headers.get('X-Etiquetas-Manta') || 0); SEM_REGISTRO = Number(r.headers.get('X-Etiquetas-Sem-Registro') || 0); SEM_CONSULTA = Number(r.headers.get('X-Etiquetas-Sem-Consulta') || 0); }
  const blob = await r.blob();
  const nome = (r.headers.get('Content-Disposition') || '').match(/filename\*?=(?:UTF-8'')?"?([^";]+)/);
  const a = ARQUIVOS[chave];
  if (a.url) URL.revokeObjectURL(a.url);
  a.url = URL.createObjectURL(blob); a.nome = nome ? decodeURIComponent(nome[1]) : padrao;
  baixar(chave);
}
let SEM_REGISTRO = 0, SEM_CONSULTA = 0;    // sem nº para anotar na planilha / sem onde conferir cancelamento (TikTok)
let REIMPRESSAS = 0, MANTAS = 0, MANTA_FORA = [], BARRADAS = null;    // BARRADAS = etiquetas já geradas antes que ficaram esperando autorização
// Gera as etiquetas do PDF. As que já foram geradas antes ficam barradas: as outras saem na hora e, para as barradas,
// abre o quadro de autorização (nome + motivo); autorizadas, saem depois num PDF só delas. Venda cancelada nunca sai.
function textoCanceladas(lista){
  if (!lista.length) return '';
  const nomes = lista.map(x => (x.conta ? x.conta + ' ' : '') + (x.pedido || 'envio ' + x.envio) + (x.skus ? ' (' + x.skus + ')' : ''));
  return 'NÃO EMBALE NEM ENVIE: ' + lista.length + ' venda(s) CANCELADA(S), a etiqueta não saiu: ' + nomes.slice(0, 15).join(' · ') + (nomes.length > 15 ? ' e mais ' + (nomes.length - 15) : '') + '. ';
}
async function gerar(){
  const impresso = agora(), reimpressao = !!AUT;
  let canceladas = [];
  if (!reimpressao) { $('eAut').hidden = true; BARRADAS = null; PULAR = [...new Set([...PULAR, ...semSkuCerto()])]; }
  progresso(reimpressao ? 'Gerando as etiquetas autorizadas…' : 'Conferindo se alguma venda foi cancelada ou já teve etiqueta e montando o PDF (10x15)…', 75);
  try {
    await baixarPdf(API_GERAR, 'envio', 'grande.pdf', impresso);
  } catch (e) {
    if (!(e instanceof JaGeradas)) throw e;
    if (reimpressao) throw new Error(e.message);                 // nome/motivo recusados: mostra o motivo
    canceladas = e.dados.canceladas || [];
    for (const x of ETQS) if (canceladas.some(c => c.pagina === x.pagina)) x.cancelada = true;
    if (canceladas.length) desenhar();
    BARRADAS = e.dados.repetidas.length ? Object.assign(e.dados, {total: e.dados.total - canceladas.length, avisoCanceladas: textoCanceladas(canceladas)}) : null;
    if (canceladas.length && !BARRADAS && canceladas.length >= e.dados.total) { progresso(null); PULAR = []; mensagem(textoCanceladas(canceladas) + 'Não há outra etiqueta para gerar neste PDF.', 'erro'); return; }
    if (BARRADAS && BARRADAS.repetidas.length >= BARRADAS.total) { progresso(null); pedirAutorizacao(); return; }   // todas repetidas: só o quadro
    PULAR = [...new Set([...PULAR, ...canceladas.map(x => x.pagina), ...e.dados.repetidas.map(x => x.pagina)])];   // as novas saem agora, sem as repetidas
    await baixarPdf(API_GERAR, 'envio', 'grande.pdf', impresso);
  }
  $('eBaixar').disabled = false;
  progresso('Montando o PDF das etiquetas pequenas (60x40, 2 por venda)…', 90);
  await baixarPdf('/api/etiquetas/pequena', 'conf', 'pequena.pdf', impresso);
  $('eBaixarConf').disabled = false;
  progresso(null);
  const semSku = ELISSON ? 0 : ETQS.filter(e => !e.itens.length).length, paradas = semSkuCerto().length, qtd = ETQS.length - PULAR.length;
  const quem = AUT ? (ELISSON ? AUT.resp + ', autorizado por ' + AUT.nome : AUT.nome) : '';
  AUT = null; PULAR = [];           // a próxima geração confere de novo
  const manta = MANTAS ? ' ' + MANTAS + ' venda(s) de manta geotêxtil: a etiqueta da metragem está no PDF grande, logo depois da etiqueta do pedido.' : '';
  const mantaFora = MANTA_FORA.length ? 'Atenção: SKU de manta fora do padrão (' + MANTA_FORA.join(', ') + '): essa venda saiu SEM a etiqueta da metragem. Confira o SKU (exemplo certo: GEO2,15_100m2). ' : '';
  if (reimpressao) {
    BARRADAS = null; $('eAut').hidden = true;
    mensagem(mantaFora + 'Pronto: ' + qtd + ' etiqueta(s) gerada(s) com autorização de ' + quem + ' (anotado na planilha). "' + ARQUIVOS.envio.nome + '" e "' + ARQUIVOS.conf.nome + '".' + manta + ' Se algum download não abriu, use os botões abaixo.', mantaFora ? '' : 'ok');
    return;
  }
  const txt = 'Pronto: ' + qtd + ' etiqueta(s) gerada(s) e anotada(s) na planilha (aba ' + ABA + '). "' + ARQUIVOS.envio.nome + '" (etiquetas 10x15 de envio) e "' + ARQUIVOS.conf.nome + '" (etiquetas 60x40 de conferência: 2 por venda, uma DENTRO e outra FORA da embalagem, mesma numeração). Impressas em ' + impresso + '.' + manta + ' Se algum download não abriu, use os botões abaixo (o navegador pode pedir para permitir vários downloads).';
  const barradas = BARRADAS ? 'Atenção: ' + BARRADAS.repetidas.length + ' etiqueta(s) ficaram barradas (já geradas antes ou sem conferência de cancelamento) e NÃO saíram nestes arquivos. Para gerar essas, peça a autorização no quadro abaixo. ' : '';
  const avisoElisson = (paradas ? 'Atenção: ' + paradas + ' etiqueta(s) NÃO saíram porque falta o SKU certo (veja o quadro abaixo). ' : '') + (COPIAS.length ? COPIAS.length + ' página(s) eram cópia de outra etiqueta deste mesmo PDF e saíram uma vez só. ' : '');
  const semConsulta = !ELISSON && SEM_CONSULTA ? SEM_CONSULTA + ' etiqueta(s) de TikTok ou sem número saíram sem conferir cancelamento: confira no UpSeller. ' : '';
  const semRegistro = SEM_REGISTRO ? SEM_REGISTRO + ' etiqueta(s) sem nenhum número não foram anotadas: se saírem de novo, o painel não percebe. ' : '';
  const atencao = textoCanceladas(canceladas) + semConsulta + semRegistro + avisoElisson + barradas + mantaFora + (semSku ? 'Atenção: ' + semSku + ' etiqueta(s) sem SKU (estão no fim). ' : '') + (AVISO_SHOPEE ? AVISO_SHOPEE + ' ' : '') + (AVISO_ML ? AVISO_ML + ' ' : '');
  mensagem(atencao + txt, canceladas.length ? 'erro' : atencao ? '' : 'ok');
  if (BARRADAS) pedirAutorizacao(true);
}
function baixar(chave){ const f = ARQUIVOS[chave]; if (!f || !f.url) return; const a = el('a', {href: f.url, download: f.nome}); document.body.append(a); a.click(); a.remove(); }
$('eBaixar').onclick = () => baixar('envio');
$('eBaixarConf').onclick = () => baixar('conf');

$('eRefazer').onclick = () => { if (ARQ && !OCUPADO) { AUT = null; PULAR = []; gerarDeNovo(); } };

// ---------- etiqueta já gerada antes: barrada até alguém autorizar (nome + motivo) ----------
function pedirAutorizacao(novasSairam){
  const d = BARRADAS, corpo = $('eAutCorpo'); corpo.replaceChildren();
  for (const x of d.repetidas) {
    const antes = !x.vezes ? 'Nunca' : x.vezes > 1 ? x.vezes + ' vezes, a última em ' + x.ultima : x.ultima;
    const quem = x.autorizado_por ? el('div', {class: 'suave pequeno'}, (x.reimpresso_por ? 'reimpresso por ' + x.reimpresso_por + ', ' : '') + 'autorizado por ' + x.autorizado_por + (x.motivo ? ': ' + x.motivo : '')) : null;
    corpo.append(el('tr', {}, el('td', {}, el('b', {}, x.seq)), el('td', {}, x.skus || '—'), el('td', {}, (x.conta ? x.conta + ' · ' : '') + (x.pedido || ('envio ' + x.envio))),
      el('td', {}, antes, quem, x.nao_conferida ? el('div', {class: 'erro pequeno'}, 'Não consegui conferir se a venda foi cancelada') : null), el('td', {}, x.pagina + 1)));
  }
  const n = d.repetidas.length, novas = d.total - n, duvida = d.repetidas.filter(x => x.nao_conferida).length;
  $('eAutTxt').textContent = (novasSairam ? 'As ' + novas + ' etiqueta(s) novas já foram geradas. ' : '') + n + ' etiqueta(s) deste PDF ficaram barradas (veja abaixo)' + (duvida ? '; em ' + duvida + ' não consegui conferir se a venda foi cancelada: olhe a venda no marketplace antes de autorizar' : ', porque já tinham sido geradas antes') + '. Para gerar essas é preciso autorização: escreva ' + (ELISSON ? 'quem está reimprimindo, ' : '') + 'o nome de quem autoriza e o motivo. Tudo fica anotado na planilha e sai um PDF só com elas.';
  $('eAutorizar').textContent = 'Autorizar e gerar as ' + n + ' barrada(s)';
  $('eAutErro').hidden = true;
  $('eAut').hidden = false;
  if (!novasSairam) mensagem((d.avisoCanceladas || '') + 'Atenção: ' + (duvida ? 'todas as outras etiquetas deste PDF ficaram barradas.' : semSkuCerto().length ? 'as etiquetas com SKU certo já foram geradas antes e as outras ' + semSkuCerto().length + ' estão paradas por falta do SKU (veja os quadros abaixo).' : 'todas as etiquetas deste PDF já foram geradas antes.') + ' Nada foi baixado.', 'erro');
  $('eAut').scrollIntoView({behavior: 'smooth', block: 'start'});
}
async function gerarDeNovo(){
  OCUPADO = true; mensagem('');
  try { await gerar(); } catch (e) { progresso(null); mensagem(e.message, 'erro'); if (BARRADAS) $('eAut').hidden = false; } finally { OCUPADO = false; }
}
$('eAutorizar').onclick = () => {
  if (OCUPADO || !BARRADAS) return;
  const nome = $('eAutNome').value.trim(), motivo = $('eAutMotivo').value.trim();
  const resp = ELISSON ? $('eAutResp').value.trim() : '';
  if (nome.length < 2 || motivo.length < 3 || (ELISSON && resp.length < 2)) { $('eAutErro').textContent = 'Escreva ' + (ELISSON ? 'quem está reimprimindo, ' : '') + 'o nome de quem autoriza e o motivo da reimpressão.'; $('eAutErro').hidden = false; return; }
  const barradas = new Set(BARRADAS.repetidas.map(x => x.pagina));
  AUT = {nome, motivo, resp};
  PULAR = ETQS.map(e => e.pagina).filter(p => !barradas.has(p));    // PDF só com as barradas (as novas já saíram)
  $('eAutMotivo').value = '';
  gerarDeNovo();
};
$('eAutCancelar').onclick = () => { $('eAut').hidden = true; BARRADAS = null; mensagem('As etiquetas barradas não foram geradas.'); };

// ---------- Elisson: etiqueta sem o SKU certo fica parada até alguém preencher ----------
function semSkuCerto(){ return ETQS.filter(e => e.falta_sku).map(e => e.pagina); }
function linhaManual(){
  const sel = el('select', {class: 'eSku', ariaLabel: 'SKU'}, el('option', {value: ''}, 'Escolha o SKU'), ...$('eRaiz').dataset.skus.split(',').map(s => el('option', {value: s}, s)));
  return el('div', {class: 'barra eItem'}, sel, el('label', {class: 'inline-campo'}, 'Qtd ', el('input', {type: 'number', class: 'eQtd', min: 1, max: 999, value: 1})));
}
function mostrarFalta(){
  const lista = ETQS.filter(e => e.falta_sku), corpo = $('eFaltaCorpo'); corpo.replaceChildren();
  $('eFalta').hidden = !lista.length;
  if (!lista.length) return;
  $('eFaltaTxt').textContent = lista.length + ' etiqueta(s) não saem enquanto o SKU não estiver certo. O melhor é arrumar no UpSeller e baixar o PDF de novo, com a Declaração de Conteúdo. Se não der, preencha aqui.';
  $('ePermitir').hidden = false; $('eFaltaForm').hidden = true; $('eFaltaErro').hidden = true;
  document.querySelector('#eFalta th.eManual').hidden = true;
  for (const e of lista) {
    const itens = el('div', {}, linhaManual()), mais = el('button', {type: 'button'}, '+ outro produto');
    mais.onclick = () => { if (itens.children.length < 8) itens.append(linhaManual()); };
    const tr = el('tr', {}, el('td', {}, e.pagina + 1), el('td', {}, e.conta), el('td', {}, e.pedido || e.envio || '', el('div', {class: 'suave pequeno'}, e.upseller)), el('td', {}, e.falta_sku), el('td', {class: 'eManual', hidden: true}, itens, mais));
    tr.dataset.pagina = e.pagina; corpo.append(tr);
  }
}
async function liberarManual(){
  const quem = $('eFaltaNome').value.trim(), novos = {};
  const recusa = t => { $('eFaltaErro').textContent = t; $('eFaltaErro').hidden = false; };
  for (const tr of $('eFaltaCorpo').children) {
    const itens = [...tr.querySelectorAll('.eItem')].map(d => ({sku: d.querySelector('.eSku').value, qtd: Number(d.querySelector('.eQtd').value)})).filter(i => i.sku);
    if (itens.some(i => !Number.isInteger(i.qtd) || i.qtd < 1 || i.qtd > 999)) return recusa('Confira a quantidade da página ' + (Number(tr.dataset.pagina) + 1) + ' (de 1 a 999).');
    if (itens.length) novos[tr.dataset.pagina] = {itens, quem};
  }
  const paginas = Object.keys(novos);
  if (!paginas.length) return recusa('Escolha o SKU de pelo menos uma etiqueta.');
  if (quem.length < 2) return recusa('Escreva o nome de quem está preenchendo.');
  OCUPADO = true; mensagem('');
  const reler = async () => { const d = await resposta(await fetch('/api/etiquetas/ler', {method: 'POST', body: formulario()})); ETQS = d.etiquetas; desenhar(d.resumo); };
  try {
    Object.assign(MANUAIS, novos);
    await reler();
    PULAR = ETQS.map(e => e.pagina).filter(p => !paginas.includes(String(p)));       // só as que acabaram de ser preenchidas
    await gerar();
    mostrarFalta();
  } catch (e) {
    progresso(null); mensagem(e.message, 'erro');
    for (const p of paginas) delete MANUAIS[p];
    try { await reler(); mostrarFalta(); } catch (_) {}
  } finally { OCUPADO = false; PULAR = []; }
}
if (ELISSON) {
  $('ePermitir').onclick = () => { $('ePermitir').hidden = true; $('eFaltaForm').hidden = false; document.querySelectorAll('#eFalta .eManual').forEach(x => { x.hidden = false; }); };
  $('eLiberar').onclick = () => { if (!OCUPADO) liberarManual(); };
}

// ---------- tela ----------
function coletaTexto(e){
  const dt = e.coleta_dt || '', hora = $('eHora').value;
  const m = dt.match(/^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}:\d{2}))?/);
  if (m) return m[3] + '/' + m[2] + ' ' + (hora || m[4] || '');
  return e.despachar ? e.despachar + (hora ? ' ' + hora : '') : '—';
}
function desenhar(resumo){
  if (resumo) {
    const c = $('eCartoes'); c.replaceChildren();
    const card = (n, t, dest) => c.append(el('div', {class: 'card' + (dest ? ' destaque' : '')}, el('b', {}, n), el('span', {}, t)));
    card(resumo.etiquetas, 'etiquetas');
    for (const [p, n] of Object.entries(resumo.por_plataforma)) card(n, {ML: 'Mercado Livre', SHOPEE: 'Shopee', TIKTOK: 'TikTok'}[p] || 'Outra');
    card(resumo.varios_produtos, 'com mais de um produto');
    MANTA_FORA = resumo.manta_fora || [];
    if (resumo.mantas) card(resumo.mantas, 'com etiqueta da manta');
    if (MANTA_FORA.length) card(MANTA_FORA.length, 'SKU de manta fora do padrão', true);
    if (resumo.sem_sku) card(resumo.sem_sku, ELISSON ? 'sem SKU (não saem)' : 'sem SKU (vão no fim)', true);
  }
  const corpo = $('eCorpo'); corpo.replaceChildren();
  let grupo = null;
  for (const e of ETQS) {
    if (e.grupo !== grupo) { grupo = e.grupo; corpo.append(el('tr', {class: 'grupo-linha'}, el('td', {colSpan: 8}, el('b', {}, 'Grupo ' + grupo)))); }
    const skus = e.itens.length ? el('div', {}, ...e.itens.map(i => el('div', {}, el('b', {}, i.sku), i.variacao ? ' (' + i.variacao + ')' : ''))) : el('span', {class: 'erro'}, 'SKU não veio no PDF');
    if (e.falta_sku && e.itens.length) skus.append(el('div', {class: 'erro pequeno'}, 'não sai: SKU sem a palavra DROP'));
    if (e.sku_manual) skus.append(el('div', {class: 'suave pequeno'}, 'SKU preenchido por ' + e.sku_manual));
    const qtds = el('div', {}, ...e.itens.map(i => el('div', {}, i.qtd > 1 ? el('b', {}, i.qtd) : String(i.qtd))));
    const plat = ({ML: 'Mercado Livre', SHOPEE: 'Shopee', TIKTOK: 'TikTok'}[e.plataforma] || '—') + (e.conta && (ELISSON || e.plataforma === 'ML') ? ' · ' + e.conta : '');
    const ped = el('div', {}, e.pedido ? el('div', {}, e.pedido) : null, e.envio ? el('div', {class: 'suave pequeno'}, 'envio ' + e.envio) : null, e.erro_ml ? el('div', {class: 'suave pequeno'}, 'ML: ' + e.erro_ml) : null, e.erro_shopee ? el('div', {class: 'erro pequeno'}, 'Shopee: ' + e.erro_shopee) : null, e.cancelada ? el('div', {class: 'erro'}, el('b', {}, 'CANCELADA: não envie')) : null);
    corpo.append(el('tr', {}, el('td', {}, el('b', {}, e.seq)), el('td', {}, e.grupo), el('td', {}, skus), el('td', {}, qtds), el('td', {}, plat), el('td', {}, ped), el('td', {}, coletaTexto(e)), el('td', {}, e.pagina + 1)));
  }
  $('eResultado').hidden = false;
}
