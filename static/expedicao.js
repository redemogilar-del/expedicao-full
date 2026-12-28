"use strict";
// Aba Expedição ML: vendas -> nota -> etiqueta -> bipe. A tela só mostra e pede; quem confere e registra é o servidor.
const $ = id => document.getElementById(id);
const CFG = $('xScript').dataset, BANCO = CFG.banco === '1';
const el = (tag, props, ...filhos) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) { if (k === 'class') e.className = v; else e[k] = v; }
  for (const f of filhos) if (f !== null && f !== undefined) e.append(f instanceof Node ? f : String(f));
  return e;
};
const ETAPAS = [
  ['nota', 'Falta nota fiscal', 'O Mercado Livre está esperando a nota destas vendas.'],
  ['imprimir', 'Pronta para imprimir', 'Já têm nota. Ao imprimir, a etiqueta fica registrada e não sai de novo sem autorização.'],
  ['embalar', 'Falta embalar', 'Etiqueta já impressa. Bipe a etiqueta quando fechar o pacote.'],
  ['coleta', 'Pronta para coleta', 'Pacotes embalados e bipados, esperando o motorista.'],
  ['canceladas', 'Canceladas: não enviar', 'Já tinham etiqueta e foram canceladas. Tire o pacote da bancada ou da pilha da coleta.'],
  ['aguardando', 'Aguardando o ML', 'O Mercado Livre ainda não liberou nota ou etiqueta destas vendas.']];
const IMPRESSA_ML = new Set(['printed', 'ready_for_pickup', 'ready_for_dispatch', 'waiting_for_pickup']);
let VENDAS = new Map(), ESTADOS = {}, ABERTAS = [], ETAPA = 'nota', SEL = new Set(), RESULT = new Map(), OCUPADO = false;

try { $('xQuem').value = localStorage.getItem('exp_quem') || ''; } catch (e) {}
$('xQuem').onchange = () => { try { localStorage.setItem('exp_quem', $('xQuem').value.trim()); } catch (e) {} };

function mensagem(t, tipo){ const m = $('xMsg'); m.textContent = t || ''; m.className = 'aviso ' + (tipo || ''); m.hidden = !t; }
async function json(url, corpo){
  const r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(corpo)});
  if (r.status === 401) { location.href = '/login'; throw new Error('Sessão expirada. Entre de novo.'); }
  let d = null; try { d = await r.json(); } catch (e) {}
  if (!r.ok || !d || d.ok === false) throw new Error((d && d.error) || ('Erro ' + r.status + '. O servidor pode estar acordando; tente de novo em 1 minuto.'));
  return d;
}
async function comTentativas(fn){            // só para LEITURA
  for (let i = 0; ; i++) { try { return await fn(); } catch (e) { if (i >= 2 || /Sessão expirada/.test(e.message)) throw e; await new Promise(r => setTimeout(r, 1200 * (i + 1))); } }
}
function travar(sim){ OCUPADO = sim; for (const id of ['xHoje', 'xProximos', 'xConferir', 'xHist']) $(id).disabled = sim; botoes(); }
async function rodar(fn){
  if (OCUPADO) return;
  travar(true); mensagem('');
  try { await fn(); } catch (e) { mensagem(e.message, 'erro'); }
  $('xProg').textContent = ''; travar(false);
}
const dataIso = d => d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
const quando = t => t && t.length >= 16 ? t.slice(8, 10) + '/' + t.slice(5, 7) + ' ' + t.slice(11, 16) : '';
const quem = () => { const q = $('xQuem').value.trim(); if (q.length < 2) { $('xQuem').focus(); throw new Error('Escreva o seu nome no alto da tela: ele fica no registro.'); } return q; };

// ---------- puxar ----------
async function puxar(prazo){
  const contas = $('xConta').value ? [$('xConta').value] : ['ML19', 'ML44'], fim = new Date(), ini = new Date(); ini.setDate(ini.getDate() - 30);
  const itens = [], feito = {};
  const mostra = () => { $('xProg').textContent = contas.map(c => c + ': ' + (feito[c] || 'lendo…')).join(' · '); };
  mostra();
  await Promise.all(contas.map(async conta => {
    const pedir = off => comTentativas(() => json('/api/vendas/pedidos', {conta, de: dataIso(ini), ate: dataIso(fim), offset: off, somente_a_enviar: true, etapa: 'todos', prazo}));
    const d = await pedir(0); itens.push(...d.itens);
    const pos = []; for (let o = d.proximo; !d.concluido && o < d.total; o += 20) pos.push(o);
    let i = 0, lidos = 0; feito[conta] = Math.min(d.proximo, d.total) + ' de ' + d.total + ' pedidos'; mostra();
    await Promise.all([0, 1, 2, 3].map(async () => { while (i < pos.length) { itens.push(...(await pedir(pos[i++])).itens); lidos++; feito[conta] = Math.min(d.proximo + lidos * 20, d.total) + ' de ' + d.total + ' pedidos'; mostra(); } }));
  }));
  VENDAS = new Map(); SEL.clear(); RESULT.clear(); fecharPainel();
  const vistos = new Set();
  for (const r of itens) {
    if (!r.envio_id || r.grupo !== 'a_enviar') continue;
    const k = r.pedido + '|' + r.mlb + '|' + r.sku + '|' + r.venda;
    if (vistos.has(k)) continue; vistos.add(k);          // página que andou enquanto lia: o mesmo item não conta duas vezes
    let v = VENDAS.get(r.envio_id);
    if (!v) VENDAS.set(r.envio_id, v = {envio: r.envio_id, conta: r.conta, venda: r.pack_id || r.pedido, itens: [], status: r.status_envio, sub: r.substatus, limite: r.limite_envio || '', rotulo: r.status_rotulo});
    v.itens.push({sku: r.sku, titulo: r.titulo, qtd: r.quantidade});
  }
  await lerEstado();
  $('xRes').hidden = false;
  ETAPA = (ETAPAS.find(([k]) => lista(k).length) || ETAPAS[0])[0];
  desenhar();
  if (BANCO && ABERTAS.length) await conferir();
  const n = lista('canceladas').length;
  if (n) mensagem(n + ' venda(s) com etiqueta foram canceladas. Veja em "Canceladas: não enviar" e tire esses pacotes da bancada.', 'erro');
  else if (!VENDAS.size) mensagem('Nenhuma venda para enviar nessa busca.', '');
}
async function lerEstado(){
  if (!BANCO) return;
  const d = await comTentativas(() => json('/api/expedicao/estado', {envios: [...VENDAS.keys()]}));
  ESTADOS = d.estados; ABERTAS = d.abertas;
  for (const a of ABERTAS) ESTADOS[a.envio] = a;
}
async function conferir(){
  const abertas = ABERTAS.filter(a => a.etapa !== 'CANCELADA'), max = Number(CFG.conferir); let falhas = 0;
  for (let i = 0; i < abertas.length; i += max) {
    $('xProg').textContent = 'Procurando canceladas entre as já impressas: ' + Math.min(i + max, abertas.length) + ' de ' + abertas.length + '…';
    try { falhas += (await json('/api/expedicao/conferir', {envios: abertas.slice(i, i + max).map(a => ({conta: a.conta, envio: a.envio}))})).resultados.filter(r => r.status === 'ERRO').length; }
    catch (e) { falhas += Math.min(max, abertas.length - i); }
  }
  await lerEstado(); desenhar();
  return falhas;
}

// ---------- etapas ----------
function etapaDe(v){
  const e = (ESTADOS[v.envio] || {}).etapa || '';
  if (e === 'CANCELADA') return ESTADOS[v.envio].separada_em ? '' : 'canceladas';
  if (e === 'COLETADA') return '';
  if (e === 'EMBALADA') return 'coleta';
  if (e === 'IMPRESSA' || IMPRESSA_ML.has(v.sub)) return 'embalar';
  if (v.status === 'ready_to_ship' && v.sub === 'invoice_pending') return 'nota';
  if (v.status === 'ready_to_ship' && v.sub === 'ready_to_print') return 'imprimir';
  return 'aguardando';
}
function todas(){       // a busca + o que está impresso/embalado no registro (mesmo que o ML já não traga na busca, como as canceladas)
  const m = new Map(VENDAS);
  for (const a of ABERTAS) if (!m.has(a.envio) && (!$('xConta').value || a.conta === $('xConta').value)) m.set(a.envio, {envio: a.envio, conta: a.conta, venda: a.venda, itens: a.itens, status: '', sub: '', limite: '', rotulo: ''});
  return [...m.values()];
}
const familia = v => v.itens.map(i => i.sku || '~').sort()[0] || '~';
const lista = k => todas().filter(v => etapaDe(v) === k).sort((a, b) => familia(a).localeCompare(familia(b), 'pt-BR') || (a.limite || '9').localeCompare(b.limite || '9'));

function situacao(v){
  const e = ESTADOS[v.envio] || {}, d = el('td', null);
  const r = RESULT.get(v.envio);
  if (e.etapa === 'CANCELADA') d.append(el('b', {class: 'ex-ruim'}, 'NÃO ENVIAR'), el('div', {class: 'suave pequeno'}, (e.etapa_antes === 'EMBALADA' ? 'Já estava embalada. ' : 'Já tinha etiqueta. ') + 'Cancelada, vista em ' + quando(e.cancelada_em)));
  else if (e.etapa === 'EMBALADA') d.append('Embalada ' + quando(e.embalada_em), el('div', {class: 'suave pequeno'}, 'por ' + e.embalada_por));
  else if (e.etapa === 'IMPRESSA') d.append('Impressa ' + quando(e.impressa_em), el('div', {class: 'suave pequeno'}, 'por ' + e.impressa_por + (e.vezes > 1 ? ' · saiu ' + e.vezes + ' vezes' : '')));
  else if (IMPRESSA_ML.has(v.sub)) d.append('Impressa por fora desta aba');
  else d.append(v.rotulo || '');
  if (e.nf_situacao === 'EMITIDA') d.append(el('div', {class: 'suave pequeno'}, 'Nota ' + (e.nf_numero || 'emitida')));
  if (e.nf_situacao === 'PEDIDA' && etapaDe(v) === 'nota') d.append(el('div', {class: 'ex-atencao pequeno'}, 'Nota pedida às ' + e.nf_em.slice(11, 16) + ', esperando o Mercado Livre'));
  if (r && r.status !== 'OK') d.append(el('div', {class: 'pequeno ' + (r.status === 'AGUARDE' || r.status === 'REPETIDA' ? 'ex-atencao' : 'ex-ruim')}, r.mensagem));
  return d;
}
function desenhar(){
  const abas = $('xEtapas'); abas.replaceChildren();
  for (const [k, nome] of ETAPAS) {
    const n = lista(k).length;
    abas.append(el('button', {type: 'button', class: 'ex-etapa' + (k === ETAPA ? ' on' : '') + (k === 'canceladas' && n ? ' ruim' : ''), role: 'tab', ariaSelected: String(k === ETAPA), onclick: () => { ETAPA = k; SEL.clear(); fecharPainel(); desenhar(); }}, el('b', null, n), ' ' + nome));
  }
  $('xDica').textContent = ETAPAS.find(e => e[0] === ETAPA)[2];
  const corpo = $('xLinhas'), vs = lista(ETAPA), marcavel = ETAPA !== 'aguardando'; corpo.replaceChildren();
  const hoje = dataIso(new Date());
  for (const v of vs) {
    const cx = el('input', {type: 'checkbox', checked: SEL.has(v.envio), disabled: !marcavel || !BANCO, ariaLabel: 'Marcar venda ' + v.venda, onchange: () => { cx.checked ? SEL.add(v.envio) : SEL.delete(v.envio); botoes(); }});
    corpo.append(el('tr', null, el('td', null, cx), el('td', null, v.conta), el('td', null, '#' + v.venda, el('div', {class: 'suave pequeno'}, 'envio ' + v.envio)),
      el('td', null, ...v.itens.map(i => el('div', {title: i.titulo || ''}, el('b', {class: i.qtd > 1 ? 'ex-qtd' : ''}, i.qtd + '×'), ' ' + (i.sku || '(sem SKU) ' + (i.titulo || ''))))),
      el('td', {class: v.limite && v.limite < hoje ? 'ex-ruim' : ''}, v.limite ? v.limite.slice(8, 10) + '/' + v.limite.slice(5, 7) + (v.limite < hoje ? ' (atrasada)' : v.limite === hoje ? ' (hoje)' : '') : '—'), situacao(v)));
  }
  if (!vs.length) corpo.append(el('tr', null, el('td', {colSpan: 6, class: 'suave'}, 'Nenhuma venda nesta etapa.')));
  botoes();
}
function botoes(){
  const reimp = ETAPA === 'embalar' || ETAPA === 'coleta';
  $('xNota').hidden = ETAPA !== 'nota'; $('xPdf').hidden = $('xZpl').hidden = !(ETAPA === 'imprimir' || reimp); $('xIrBipar').hidden = !reimp;
  $('xPdf').textContent = reimp ? 'Imprimir de novo (PDF)' : 'Imprimir etiquetas (PDF)'; $('xPdf').className = reimp ? 'sec' : 'primario'; $('xSeparei').hidden = ETAPA !== 'canceladas';
  for (const id of ['xNota', 'xPdf', 'xZpl', 'xSeparei']) $(id).disabled = OCUPADO || !SEL.size || !BANCO;
  $('xMarc').textContent = SEL.size ? SEL.size + ' marcada(s)' : '';
  const n = lista(ETAPA).length; $('xTodas').checked = !!n && SEL.size === n; $('xTodas').disabled = OCUPADO || !BANCO || ETAPA === 'aguardando';
}
$('xTodas').onchange = () => { SEL = new Set($('xTodas').checked ? lista(ETAPA).map(v => v.envio) : []); desenhar(); };
$('xConta').onchange = () => { if (!$('xRes').hidden) mensagem('Loja trocada: puxe as vendas de novo.', ''); };

// ---------- painel de confirmação ----------
function fecharPainel(){ $('xPainel').hidden = true; $('xPainel').replaceChildren(); }
function painel(...filhos){ const p = $('xPainel'); p.replaceChildren(...filhos); p.hidden = false; p.scrollIntoView({block: 'nearest'}); }
const marcadas = () => lista(ETAPA).filter(v => SEL.has(v.envio));
function resumo(res, nomes){
  const c = {}; for (const r of res) c[r.status] = (c[r.status] || 0) + 1;
  mensagem(Object.entries(nomes).filter(([k]) => c[k]).map(([k, t]) => c[k] + ' ' + t).join(' · ') + '.', c.ERRO || c.CANCELADA ? 'erro' : c.REPETIDA || c.PULADO || c.AGUARDE ? '' : 'ok');
}

$('xNota').onclick = () => {
  const vs = marcadas(), lojas = [...new Set(vs.map(v => v.conta))].join(' e ');
  painel(el('h2', null, 'Emitir ' + vs.length + ' nota(s) fiscal(is) — ' + lojas),
    el('p', null, 'As notas saem de verdade pelo emissor do Mercado Livre. Se alguma destas vendas já teve nota emitida pelo UpSeller ou pelo Bling e ela não chegou ao Mercado Livre, desmarque: eu não enxergo as notas de lá.'),
    el('div', {class: 'barra'}, el('button', {type: 'button', class: 'primario', onclick: () => rodar(() => emitir(vs))}, 'Emitir ' + vs.length + ' nota(s)'), el('button', {type: 'button', class: 'sec', onclick: fecharPainel}, 'Voltar')));
};
async function emitir(vs){
  const q = quem(), max = Number(CFG.notas), res = []; fecharPainel();
  for (let i = 0; i < vs.length; i += max) {
    $('xProg').textContent = 'Emitindo notas: ' + i + ' de ' + vs.length + '… não feche a tela.';
    const lote = vs.slice(i, i + max);
    try { res.push(...(await json('/api/expedicao/nota', {confirmacao: CFG.confirma, quem: q, envios: lote.map(v => ({conta: v.conta, envio: v.envio}))})).resultados); }
    catch (e) {                                  // caiu no meio: não repete, para não pedir a mesma nota de novo
      res.push(...lote.map(v => ({envio: v.envio, status: 'AGUARDE', mensagem: 'Não sei se a nota saiu (' + e.message + '). Espere 10 minutos e emita de novo por aqui; eu confiro antes.'}))); break;
    }
  }
  for (const r of res) { RESULT.set(r.envio, r); const v = VENDAS.get(r.envio); if (r.status === 'OK' && v) { v.sub = 'ready_to_print'; v.rotulo = 'Nota emitida, etiqueta a imprimir'; } }
  SEL.clear(); await lerEstado(); desenhar();
  resumo(res, {OK: 'nota(s) emitida(s)', AGUARDE: 'sem confirmação ainda', PULADO: 'pulada(s)', CANCELADA: 'cancelada(s)', ERRO: 'com erro (veja na linha)'});
}

const pedirImpressao = formato => {
  const vs = marcadas();
  if (ETAPA === 'imprimir') { rodar(() => imprimir(vs, formato)); return; }
  painelReimpressao(vs, formato);
};
function painelReimpressao(vs, formato){
  const aut = el('input', {type: 'text', maxLength: 80}), mot = el('input', {type: 'text', maxLength: 300, placeholder: 'Ex.: etiqueta rasgou'});
  painel(el('h2', null, 'Imprimir de novo ' + vs.length + ' etiqueta(s)'), el('p', null, 'Estas etiquetas já saíram uma vez. Jogue fora a etiqueta antiga para não virar dois pacotes.'),
    el('div', {class: 'ex-campos'}, el('label', null, 'Quem autoriza', aut), el('label', null, 'Motivo', mot)),
    el('div', {class: 'barra'}, el('button', {type: 'button', class: 'primario', onclick: () => rodar(async () => {
      if (aut.value.trim().length < 2 || mot.value.trim().length < 3) throw new Error('Escreva quem autoriza e o motivo.');
      await imprimir(vs, formato, aut.value.trim(), mot.value.trim());
    })}, 'Autorizar e imprimir'), el('button', {type: 'button', class: 'sec', onclick: fecharPainel}, 'Voltar')));
}
$('xPdf').onclick = () => pedirImpressao('pdf');
$('xZpl').onclick = () => pedirImpressao('zpl');

function baixar(b64, nome, tipo){
  const bin = atob(b64), u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
  const url = URL.createObjectURL(new Blob([u], {type: tipo})), a = el('a', {href: url, download: nome}); document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 600000);
  return url;
}
async function imprimir(vs, formato, autorizado_por = '', motivo = ''){
  const q = quem(), max = Number(CFG.imprimir), res = [], arquivos = []; let planilha = true, caiu = ''; fecharPainel();
  const lotes = []; for (const c of ['ML19', 'ML44']) { const d = vs.filter(v => v.conta === c); for (let i = 0; i < d.length; i += max) lotes.push(d.slice(i, i + max)); }
  for (const [n, lote] of lotes.entries()) {
    $('xProg').textContent = 'Conferindo e baixando etiquetas: arquivo ' + (n + 1) + ' de ' + lotes.length + '… não feche a tela.';
    try {
      const d = await json('/api/expedicao/imprimir', {quem: q, formato, autorizado_por, motivo, envios: lote.map(v => ({conta: v.conta, envio: v.envio}))});
      res.push(...d.resultados); planilha = planilha && d.planilha_ok;
      if (d.arquivo) arquivos.push([baixar(d.arquivo, d.nome, formato === 'pdf' ? 'application/pdf' : 'text/plain'), d.nome, d.resultados.filter(r => r.status === 'OK').length]);
    } catch (e) { caiu = e.message; break; }
  }
  for (const r of res) RESULT.set(r.envio, r);
  SEL.clear(); await lerEstado(); desenhar();
  if (caiu) mensagem('Parei no meio: ' + caiu + ' As que aparecem em "Falta embalar" sem você ter o arquivo precisam de "Imprimir de novo".', 'erro');
  else resumo(res, {OK: 'etiqueta(s) no arquivo', REPETIDA: 'barrada(s) porque já saíram', PULADO: 'pulada(s)', CANCELADA: 'cancelada(s), não impressa(s)', ERRO: 'com erro (veja na linha)'});
  const rep = res.filter(r => r.status === 'REPETIDA').map(r => r.envio);
  const partes = [];
  if (arquivos.length) partes.push(el('h2', null, 'Arquivos prontos'), el('ul', null, ...arquivos.map(([u, nome, n]) => el('li', null, el('a', {href: u, download: nome, target: '_blank'}, nome), ' (' + n + ' etiqueta(s))'))));
  if (!planilha) partes.push(el('p', {class: 'ex-atencao'}, 'Não consegui avisar a aba Etiquetas UpSeller destas etiquetas. Não imprima estas mesmas vendas por lá.'));
  if (rep.length) partes.push(el('p', null, rep.length + ' etiqueta(s) já tinham saído antes e ficaram de fora: ' + rep.join(', ') + '.'),
    el('button', {type: 'button', class: 'sec', onclick: () => painelReimpressao(todas().filter(v => rep.includes(v.envio)), formato)}, 'Imprimir essas de novo (com autorização)'));
  if (partes.length) painel(...partes);
}

$('xSeparei').onclick = () => rodar(async () => {
  const vs = marcadas(), q = quem(); let n = 0;
  for (let i = 0; i < vs.length; i += 200) n += (await json('/api/expedicao/separadas', {quem: q, envios: vs.slice(i, i + 200).map(v => ({conta: v.conta, envio: v.envio}))})).separadas;
  SEL.clear(); await lerEstado(); desenhar(); mensagem(n + ' pacote(s) cancelado(s) separado(s).', 'ok');
});
$('xHoje').onclick = () => rodar(() => puxar('hoje'));
$('xProximos').onclick = () => rodar(() => puxar('proximos'));
$('xConferir').onclick = () => rodar(async () => {
  if (!BANCO) throw new Error('O banco de dados ainda não está ligado.');
  await lerEstado(); const falhas = await conferir(); $('xRes').hidden = false;
  const n = lista('canceladas').length; if (n) ETAPA = 'canceladas'; desenhar();
  mensagem((n ? n + ' venda(s) canceladas com etiqueta: não envie.' : 'Nenhuma cancelada entre as que já têm etiqueta.') + (falhas ? ' Não consegui conferir ' + falhas + ': clique de novo.' : ''), n || falhas ? 'erro' : 'ok');
});
$('xHist').onclick = () => rodar(async () => {
  const r = await fetch('/api/expedicao/historico', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({de: $('xDe').value, ate: $('xAte').value})});
  if (!r.ok) { let d = null; try { d = await r.json(); } catch (e) {} throw new Error((d && d.error) || 'Erro ' + r.status); }
  const a = el('a', {href: URL.createObjectURL(await r.blob()), download: 'registro_expedicao_' + $('xDe').value + '_a_' + $('xAte').value + '.xlsx'}); document.body.append(a); a.click(); a.remove();
});
