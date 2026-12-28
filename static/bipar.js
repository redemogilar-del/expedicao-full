"use strict";
// Tela de bipar: leitor (digita e dá Enter) ou câmera. Os bipes entram numa fila e são resolvidos na ordem.
const $ = id => document.getElementById(id);
const el = (tag, props, ...filhos) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) { if (k === 'class') e.className = v; else e[k] = v; }
  for (const f of filhos) if (f !== null && f !== undefined) e.append(f instanceof Node ? f : String(f));
  return e;
};
const DICAS = {embalar: 'Bipe quando fechar o pacote: mostra se já foi embalado e se a venda foi cancelada, e deixa pronto para a coleta.',
  coleta: 'Bipe na hora de entregar ao motorista: só passa o que foi embalado e não foi cancelado.', consultar: 'Só mostra a situação, sem registrar etapa.'};
const modo = () => document.querySelector('input[name=bModo]:checked').value;
const mostraDica = () => { $('bDica').textContent = DICAS[modo()]; };
document.querySelectorAll('input[name=bModo]').forEach(r => { r.onchange = () => { mostraDica(); if (!STREAM) $('bCodigo').focus(); }; });
try { $('bQuem').value = localStorage.getItem('exp_quem') || ''; } catch (e) {}
$('bQuem').onchange = () => { try { localStorage.setItem('exp_quem', $('bQuem').value.trim()); } catch (e) {} };

let FILA = [], RODANDO = false, SOM = null, STREAM = null, LEITOR = null, ULT = {t: '', q: 0};

async function json(url, corpo){
  const r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(corpo)});
  if (r.status === 401) { location.href = '/login'; throw new Error('Sessão expirada. Entre de novo.'); }
  let d = null; try { d = await r.json(); } catch (e) {}
  if (!r.ok || !d || d.ok === false) throw new Error((d && d.error) || ('Erro ' + r.status + '. O servidor pode estar acordando; espere 1 minuto e bipe de novo.'));
  return d;
}
function apito(cor){
  try {
    SOM = SOM || new AudioContext(); SOM.resume();
    const notas = cor === 'verde' ? [[1000, 0, .12]] : cor === 'amarelo' ? [[500, 0, .15], [500, .22, .15]] : cor === 'azul' ? [[750, 0, .1]] : [[220, 0, .5], [180, .55, .5]];
    for (const [f, ini, dur] of notas) { const o = SOM.createOscillator(), g = SOM.createGain(); o.type = cor === 'vermelho' ? 'square' : 'sine'; o.frequency.value = f; g.gain.value = .25; o.connect(g).connect(SOM.destination); o.start(SOM.currentTime + ini); o.stop(SOM.currentTime + ini + dur); }
  } catch (e) {}
  if (navigator.vibrate) navigator.vibrate(cor === 'verde' ? 80 : cor === 'vermelho' ? [300, 100, 300] : [120, 80, 120]);
}
function estado(){ $('bEstado').textContent = RODANDO ? 'Conferindo no Mercado Livre…' + (FILA.length ? ' (' + FILA.length + ' na fila)' : '') : ''; }

function entrar(texto){
  texto = String(texto || '').trim(); if (!texto) return;
  const m = modo(), quem = $('bQuem').value.trim();
  if (m !== 'consultar' && quem.length < 2) { mostrar({cor: 'vermelho', titulo: 'Falta o seu nome', texto: 'Escreva o seu nome e bipe de novo. Nada foi registrado.', itens: []}); $('bQuem').focus(); return; }
  FILA.push({codigo: texto, modo: m, quem}); rodar();
}
async function rodar(){
  if (RODANDO) return;
  RODANDO = true;
  while (FILA.length) {
    const b = FILA.shift(); estado();
    let r;
    try { r = await json('/api/expedicao/bipar', b); }
    catch (e) { r = {cor: 'vermelho', titulo: 'Não consegui conferir', texto: e.message + ' Não envie ainda: bipe de novo.', envio: '', itens: []}; }
    mostrar(r, b); apito(r.cor); ultimo(r, b);
  }
  RODANDO = false; estado();
}
function mostrar(r, b){
  const c = $('bRes'); c.hidden = false; c.className = 'bp-res bp-' + r.cor;
  c.replaceChildren(el('h2', null, r.titulo), el('p', null, r.texto),
    ...r.itens.map(i => el('div', {class: 'bp-item'}, el('span', {class: 'bp-qtd'}, i.qtd + '×'), el('span', null, el('b', null, i.sku || '(sem SKU)'), el('small', null, i.titulo || '')))),
    r.envio ? el('p', {class: 'bp-num'}, [r.conta, r.venda && 'venda ' + r.venda, 'envio ' + r.envio].filter(Boolean).join(' · ')) : (b ? el('p', {class: 'bp-num'}, 'Lido: ' + b.codigo.slice(0, 60)) : null) || '');
  c.scrollIntoView({block: 'nearest', behavior: 'smooth'});
  if (r.desfazer) c.append(el('button', {type: 'button', class: 'sec', onclick: () => pedirDesfazer(r, c)}, 'Bipei errado: desfazer'));
}
function pedirDesfazer(r, c){
  const m = el('input', {type: 'text', maxLength: 300, placeholder: 'Ex.: bipei o pacote errado'});
  const f = el('form', {class: 'bp-form', onsubmit: async ev => {
    ev.preventDefault();
    try { const d = await json('/api/expedicao/desfazer-bipe', {envio: r.envio, quem: $('bQuem').value.trim(), motivo: m.value.trim()});
      mostrar({cor: 'azul', titulo: d.feito ? 'Bipe desfeito' : 'Nada para desfazer', texto: d.feito ? 'O pacote voltou para "Falta embalar".' : 'Este pacote não está mais como embalado.', envio: r.envio, conta: r.conta, venda: r.venda, itens: r.itens});
    } catch (e) { m.setCustomValidity(e.message); m.reportValidity(); m.oninput = () => m.setCustomValidity(''); }
    if (!STREAM) $('bCodigo').focus();
  }}, el('label', null, 'Motivo', m), el('button', {type: 'submit'}, 'Desfazer'));
  c.lastChild.replaceWith(f); m.focus();
}
function ultimo(r, b){
  $('bUltCaixa').hidden = false;
  const u = $('bUltimos'); u.prepend(el('li', null, el('span', {class: 'bp-bola bp-' + r.cor}), new Date().toLocaleTimeString('pt-BR', {hour: '2-digit', minute: '2-digit', second: '2-digit'}) + ' · ' + r.titulo + ' · ' + (r.envio || b.codigo.slice(0, 30))));
  while (u.children.length > 30) u.lastChild.remove();
}
$('bForm').onsubmit = ev => { ev.preventDefault(); entrar($('bCodigo').value); $('bCodigo').value = ''; $('bCodigo').focus(); };

// ---------- câmera ----------
function lido(texto){       // o mesmo código parado na frente da câmera conta uma vez só (4 s sem ver para poder repetir)
  const agora = Date.now(); if (texto === ULT.t && agora - ULT.q < 4000) { ULT.q = agora; return; }
  ULT = {t: texto, q: agora}; entrar(texto);
}
const carregarZxing = () => window.ZXing ? Promise.resolve() : new Promise((ok, erro) => document.body.append(el('script', {src: $('bScript').dataset.zxing, onload: ok, onerror: () => erro(new Error('Não consegui carregar o leitor da câmera.'))})));
async function abrirCamera(){
  if (!navigator.mediaDevices) throw new Error('Este navegador não deixa usar a câmera.');
  const s = await navigator.mediaDevices.getUserMedia({video: {facingMode: 'environment', width: {ideal: 1280}}, audio: false});
  STREAM = s; const v = $('bVideo'); v.srcObject = s; v.hidden = false; await v.play();
  $('bCamera').textContent = 'Fechar a câmera';
  const nativo = 'BarcodeDetector' in window ? await BarcodeDetector.getSupportedFormats() : [];
  if (nativo.includes('code_128') && nativo.includes('qr_code')) {
    const d = new BarcodeDetector({formats: ['code_128', 'qr_code']});
    const olhar = async () => { if (STREAM !== s) return; try { const c = await d.detect(v); if (c.length) lido(c[0].rawValue); } catch (e) {} setTimeout(olhar, 150); };
    olhar(); return;
  }
  await carregarZxing(); if (STREAM !== s) return;
  const h = new Map([[ZXing.DecodeHintType.POSSIBLE_FORMATS, [ZXing.BarcodeFormat.CODE_128, ZXing.BarcodeFormat.QR_CODE]], [ZXing.DecodeHintType.TRY_HARDER, true]]);
  LEITOR = new ZXing.MultiFormatReader(); LEITOR.setHints(h);
  const tela = document.createElement('canvas'), x = tela.getContext('2d', {willReadFrequently: true});
  const olhar = () => {
    if (STREAM !== s) return;
    if (v.videoWidth) {
      tela.width = v.videoWidth; tela.height = v.videoHeight; x.drawImage(v, 0, 0);
      try { lido(LEITOR.decode(new ZXing.BinaryBitmap(new ZXing.HybridBinarizer(new ZXing.HTMLCanvasElementLuminanceSource(tela)))).getText()); } catch (e) {}
      LEITOR.reset();
    }
    setTimeout(olhar, 200);
  };
  olhar();
}
function fecharCamera(){ if (STREAM) STREAM.getTracks().forEach(t => t.stop()); STREAM = null; $('bVideo').hidden = true; $('bVideo').srcObject = null; $('bCamera').textContent = 'Usar a câmera'; }
$('bCamera').onclick = async () => {
  if (STREAM) { fecharCamera(); return; }
  apito('azul');                                   // o celular só libera o som depois de um toque
  try { await abrirCamera(); } catch (e) { fecharCamera(); $('bEstado').textContent = e.name === 'NotAllowedError' ? 'Libere a câmera para este site no navegador.' : e.name === 'NotFoundError' ? 'Não encontrei câmera neste aparelho.' : e.message; }
};
document.addEventListener('visibilitychange', () => { if (document.hidden) fecharCamera(); });
mostraDica(); $('bCodigo').focus();
