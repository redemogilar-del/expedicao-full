"use strict";
const $ = id => document.getElementById(id);
const el = (tag, props, ...filhos) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) { if (k === 'class') e.className = v; else if (k.startsWith('aria-')) e.setAttribute(k, v); else e[k] = v; }
  for (const f of filhos) if (f !== null && f !== undefined) e.append(f instanceof Node ? f : String(f));
  return e;
};
const CONTAS = ['ML19', 'ML44'], UMA_HORA = 60, ESCALA = 90;
const CONFIRMACAO = $('pLista').dataset.confirmacao, MAX = Number($('pLista').dataset.max);
let PERGUNTAS = [], BUSCA_ATUAL = 0, EXPANDIDA = false;
const CONHEC = new Map(), CONHEC_ABERTO = new Set(), CONHEC_ESCOLHA = new Map(), CONHEC_LIGADO = $('pLista').dataset.conhecimento === '1';
const IA_LIGADA = $('pLista').dataset.ia === '1';
const SUGESTOES = new Map(), PEDINDO = new Set();
const ORIENTACOES = new Map(), ESCOPOS = new Map(), RASCUNHO_IA = new Map();
const RASCUNHOS = new Map(), ABERTAS = new Set(), CONFIRMANDO = new Set(), ENVIANDO = new Set(), RETORNOS = new Map();

function mensagem(texto){ const m = $('pMsg'); m.textContent = texto || ''; m.hidden = !texto; }
const ESPERA_MAX = 100000;   // sem isto, uma conexão que morre no caminho deixa a tela em "Buscando…" para sempre
async function json(url, corpo){
  const corte = new AbortController(), relogio = setTimeout(() => corte.abort(), ESPERA_MAX);
  try { return await pedir(url, corpo, corte.signal); }
  catch (e) { throw corte.signal.aborted ? new Error('O servidor não respondeu a tempo. Espere um minuto e tente de novo.') : e instanceof TypeError ? new Error('Sem conexão com o servidor. Confira a internet e tente de novo.') : e; }
  finally { clearTimeout(relogio); }
}
async function pedir(url, corpo, signal){
  const r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(corpo), signal});
  if (r.status === 401) { location.href = '/login'; throw new Error('Sessão expirada'); }
  let d = null; try { d = await r.json(); } catch (e) {}
  if (!r.ok || !d || d.ok === false) throw new Error((d && d.error) || ('Erro ' + r.status + '. O servidor pode estar acordando; tente de novo em 1 minuto.'));
  return d;
}
// Leituras (listar, prazo): uma nova tentativa automática, porque o Mercado Livre às vezes falha uma vez e acerta na seguinte.
async function jsonLeitura(url, corpo){
  try { return await json(url, corpo); }
  catch (e) { await new Promise(r => setTimeout(r, 1500)); return json(url, corpo); }
}
const brl = v => (v === null || v === undefined) ? '' : Number(v).toLocaleString('pt-BR', {style: 'currency', currency: 'BRL'});
function duracao(min){
  if (min === null || min === undefined) return 'Sem dados';
  if (min < 60) return Math.round(min) + ' min';
  if (min < 1440) { const h = Math.floor(min / 60), m = Math.round(min % 60); return h + ' h' + (m ? ' ' + m + ' min' : ''); }
  const d = Math.round(min / 1440); return d + (d === 1 ? ' dia' : ' dias');
}
const minutosDesde = iso => { const t = Date.parse(iso); return isNaN(t) ? null : Math.max(0, (Date.now() - t) / 60000); };
function idade(iso){
  const m = minutosDesde(iso);
  if (m === null) return '';
  if (m < 1) return 'Agora';
  if (m < 60) { const n = Math.floor(m); return 'Há ' + n + (n === 1 ? ' minuto' : ' minutos'); }
  if (m < 1440) { const n = Math.floor(m / 60); return 'Há ' + n + (n === 1 ? ' hora' : ' horas'); }
  const n = Math.floor(m / 1440); return 'Há ' + n + (n === 1 ? ' dia' : ' dias');
}

// ---------- prazo de resposta ----------
function linhaPrazo(p){
  const lento = p.minutos !== null && p.minutos > UMA_HORA, largura = p.minutos === null ? 0 : Math.max(1, Math.min(100, p.minutos / ESCALA * 100));
  const barra = el('i', {class: 'pg-barra ' + (lento ? 'pg-lento' : 'pg-rapido')}); barra.style.width = largura + '%';
  return el('div', {class: 'pg-linha', title: p.nome + ': ' + duracao(p.minutos)},
    el('span', {class: 'pg-nome'}, p.nome), el('span', {class: 'pg-trilha'}, barra), el('span', {class: 'pg-valor'}, duracao(p.minutos)));
}
function cartaoPrazo(d){
  const ruim = d.total !== null && d.total > UMA_HORA;
  const caixa = el('div', {class: 'pg-prazo'},
    el('h2', null, 'Prazo de resposta ', el('span', {class: 'tag'}, d.conta)),
    el('div', {class: 'pg-total'}, el('b', null, duracao(d.total)), ruim ? el('span', {class: 'tag v-prejuizo'}, 'Mais de 1 hora') : null),
    el('p', {class: 'suave pequeno'}, 'Média dos últimos 14 dias.' + (d.aumento ? ' O Mercado Livre estima até ' + d.aumento + '% mais vendas respondendo em até 1 hora.' : '')));
  if (d.periodos.length) {
    const escala = el('div', {class: 'pg-linha pg-eixo'}, el('span'), el('span', {class: 'pg-marcas'}, el('span', null, '0'), el('span', null, '30 min'), el('span', null, '1 h'), el('span', null, '+1h30')), el('span'));
    caixa.append(...d.periodos.map(linhaPrazo), escala);
  } else caixa.append(el('p', {class: 'suave pequeno'}, 'Esta conta ainda não tem dados de prazo.'));
  return caixa;
}
async function carregarPrazos(){
  const res = await Promise.allSettled(CONTAS.map(conta => jsonLeitura('/api/perguntas/prazo', {conta})));
  $('pPrazos').replaceChildren(...res.map((r, i) => r.status === 'fulfilled' ? cartaoPrazo(r.value)
    : el('div', {class: 'pg-prazo'}, el('h2', null, 'Prazo de resposta ', el('span', {class: 'tag'}, CONTAS[i])), el('p', {class: 'erro pequeno'}, r.reason.message))));
}

// ---------- lista ----------
async function carregar(){
  const pedido = ++BUSCA_ATUAL, situacao = $('pSituacao').value;   // lê tudo; o período é aplicado na tela (`noPeriodo`), para contar também as mais antigas
  $('pAtualizar').disabled = true; $('pTotal').textContent = 'Buscando perguntas…'; mensagem('');
  const res = await Promise.allSettled(CONTAS.map(conta => jsonLeitura('/api/perguntas/listar', {conta, situacao, dias: null, detalhes: false})));
  if (pedido !== BUSCA_ATUAL) return;
  const avisos = []; PERGUNTAS = [];
  res.forEach((r, i) => {
    if (r.status === 'rejected') { avisos.push(CONTAS[i] + ': ' + r.reason.message); return; }
    PERGUNTAS.push(...r.value.perguntas);
    if (r.value.incompleto) avisos.push(CONTAS[i] + ': mostrando só as ' + r.value.perguntas.length + ' mais recentes de ' + r.value.total + '.');
  });
  RETORNOS.clear(); CONFIRMANDO.clear(); mensagem(avisos.join(' '));
  const lista = filtradas();
  if (lista.length && !lista.some(q => ABERTAS.has(q.id))) ABERTAS.add(lista[0].id);   // como no ML: a primeira já vem aberta
  $('pAtualizar').disabled = false; desenhar();
  completar(pedido, avisos);
}
// As perguntas aparecem na hora; foto, título, SKU e apelido chegam em seguida, aos poucos, na ordem da tela.
const LOTE_DETALHES = 20;
async function completar(pedido, avisos){
  const falhou = new Set();
  await Promise.all(CONTAS.map(async conta => {
    const minhas = filtradas(true).filter(q => q.conta === conta && !q.pronta);
    for (let i = 0; i < minhas.length && pedido === BUSCA_ATUAL; i += LOTE_DETALHES) {
      const lote = minhas.slice(i, i + LOTE_DETALHES);
      try {
        const d = await jsonLeitura('/api/perguntas/detalhes', {conta, mlbs: [...new Set(lote.map(q => q.mlb).filter(m => /^MLB\d{6,14}$/.test(m)))], compradores: [...new Set(lote.map(q => q.comprador_id).filter(Boolean))]});
        if (pedido !== BUSCA_ATUAL) return;
        lote.forEach(q => { q.item = d.itens[q.mlb] || null; q.comprador = d.compradores[q.comprador_id] || ''; q.pronta = true; });
        if (d.itens_falharam) falhou.add(conta);
      } catch (e) { falhou.add(conta); lote.forEach(q => { q.pronta = true; }); }
      if (pedido === BUSCA_ATUAL) desenhar();
    }
  }));
  if (pedido === BUSCA_ATUAL && falhou.size) mensagem([...avisos, [...falhou].join(' e ') + ': não consegui ler os dados de alguns anúncios. Clique em Atualizar.'].join(' '));
}
// Período da tela (padrão: últimos 7 dias; as mais antigas só saem da vista, nada é apagado nem respondido no ML).
function noPeriodo(q){
  const dias = Number($('pDias').value);
  if (!dias) return true;
  const quando = Date.parse(q.data);
  return !quando || quando >= Date.now() - dias * 86400000;
}
function filtradas(todas){
  const conta = todas ? '' : $('pConta').value, termo = todas ? '' : $('pBusca').value.trim().toLowerCase(), sinal = $('pOrdem').value === 'asc' ? 1 : -1;
  const lista = PERGUNTAS.filter(q => {
    if (!noPeriodo(q)) return false;
    if (conta && q.conta !== conta) return false;
    if (!termo) return true;
    return [q.texto, q.mlb, q.comprador, q.item && q.item.sku, q.item && q.item.titulo].some(v => String(v || '').toLowerCase().includes(termo));
  });
  return lista.sort((a, b) => sinal * ((Date.parse(a.data) || 0) - (Date.parse(b.data) || 0)));
}
function desenhar(){
  const lista = filtradas();
  const fora = PERGUNTAS.filter(q => !noPeriodo(q)), porConta = c => fora.filter(q => q.conta === c).length;
  $('pTotal').textContent = lista.length + (lista.length === 1 ? ' pergunta' : ' perguntas') +
    (fora.length ? ' · fora do período (mais antigas, escondidas): ' + fora.length + ' (ML19: ' + porConta('ML19') + ', ML44: ' + porConta('ML44') + ')' : '');
  const foco = document.activeElement, campo = foco && foco.dataset ? foco.dataset.campo : '', ini = campo ? foco.selectionStart : 0, fim = campo ? foco.selectionEnd : 0;
  $('pLista').replaceChildren(...lista.map(cartao));
  if (campo) {   // a tela se redesenha quando algo chega; quem está digitando continua no mesmo ponto
    const novo = [...$('pLista').querySelectorAll('[data-campo]')].find(e => e.dataset.campo === campo);
    if (novo && !novo.disabled) { novo.focus({preventScroll: true}); novo.setSelectionRange(ini, fim); }
  }
  $('pVazio').hidden = lista.length > 0;
  $('pVazio').textContent = PERGUNTAS.length ? 'Nada encontrado com estes filtros.' : ($('pSituacao').value === 'a_responder' ? 'Nenhuma pergunta para responder.' : 'Nenhuma pergunta neste período.');
}
const ROTULOS = {ANSWERED: 'Respondida', UNANSWERED: 'A responder', CLOSED_UNANSWERED: 'Encerrada sem resposta', UNDER_REVIEW: 'Em análise', BANNED: 'Removida pelo Mercado Livre'};
function cartao(q){
  const aberta = EXPANDIDA || ABERTAS.has(q.id), it = q.item || {};
  const foto = it.thumb ? el('img', {class: 'pg-foto', src: it.thumb, alt: '', loading: 'lazy'}) : el('span', {class: 'pg-foto pg-sem-foto', 'aria-hidden': 'true'}, '?');
  const topo = el('button', {type: 'button', class: 'pg-topo', ariaExpanded: String(aberta), onclick: () => { if (ABERTAS.has(q.id)) ABERTAS.delete(q.id); else ABERTAS.add(q.id); desenhar(); }},
    foto,
    el('span', {class: 'pg-produto'}, el('small', null, 'SKU ' + (it.sku || '—') + ' · ' + q.mlb), el('span', {class: 'pg-titulo'}, it.titulo || (q.pronta ? 'Dados do anúncio indisponíveis' : 'Carregando o anúncio…'))),
    el('span', {class: 'pg-dado'}, it.estoque === null || it.estoque === undefined ? '' : it.estoque + ' unidades'),
    el('b', {class: 'pg-dado'}, brl(it.preco)),
    el('span', {class: 'pg-dado suave'}, it.frete_gratis ? 'Frete grátis' : ''),
    el('span', {class: 'tag'}, q.conta),
    el('span', {class: 'pg-seta', 'aria-hidden': 'true'}, aberta ? '⌃' : '⌄'));
  const caixa = el('article', {class: 'pg-cartao'}, topo);
  if (!aberta) { caixa.append(el('p', {class: 'pg-previa'}, el('i', {class: 'pg-marca'}), q.texto || 'Texto removido pelo Mercado Livre.', el('span', {class: 'suave pequeno'}, idade(q.data)))); return caixa; }
  caixa.append(corpo(q)); return caixa;
}
function corpo(q){
  const quem = q.comprador || (q.comprador_id ? 'Cliente nº ' + q.comprador_id : 'Cliente');
  const atrasa = q.situacao === 'UNANSWERED' && minutosDesde(q.data) > UMA_HORA;
  const c = el('div', {class: 'pg-corpo'},
    el('p', {class: 'suave pequeno pg-quem'}, quem, (q.item && q.item.link) ? el('a', {href: q.item.link, target: '_blank', rel: 'noopener noreferrer'}, 'Ver anúncio') : null),
    el('p', {class: 'pg-pergunta'}, el('i', {class: 'pg-marca'}), el('b', null, q.texto || 'Texto removido pelo Mercado Livre.'), el('span', {class: 'suave pequeno'}, idade(q.data)), atrasa ? el('span', {class: 'pg-atraso pequeno'}, '! Afeta seu tempo de resposta') : null));
  if (q.situacao === 'UNANSWERED') c.append(...formulario(q));
  else {
    if (q.resposta) c.append(el('div', {class: 'pg-resposta'}, el('small', {class: 'suave'}, 'Resposta' + (q.resposta.data ? ' · ' + new Date(q.resposta.data).toLocaleString('pt-BR') : '')), el('p', null, q.resposta.texto || 'Texto removido pelo Mercado Livre.')));
    else c.append(el('p', {class: 'suave pequeno'}, ROTULOS[q.situacao] || q.situacao));
  }
  const ret = RETORNOS.get(q.id);
  if (ret) c.append(el('p', {class: 'aviso' + (ret.status === 'OK' ? ' ok' : ret.status === 'ERRO' ? ' erro' : ''), role: 'status'}, ret.mensagem));
  return c;
}
function formulario(q){
  const envia = ENVIANDO.has(q.id), confirma = CONFIRMANDO.has(q.id);
  const texto = el('textarea', {class: 'pg-texto', rows: 3, maxLength: MAX, placeholder: 'Você pode enviar apenas 1 resposta. Não inclua dados de contato.', value: RASCUNHOS.get(q.id) || '', disabled: envia, readOnly: confirma, ariaLabel: 'Resposta para a pergunta'});
  const conta = el('span', {class: 'suave pequeno'}, texto.value.length + ' / ' + MAX);
  const botao = el('button', {type: 'button', class: 'primario', disabled: !texto.value.trim() || envia, onclick: () => { CONFIRMANDO.add(q.id); RETORNOS.delete(q.id); desenhar(); }}, 'Responder');
  texto.dataset.campo = 'r' + q.id;
  texto.oninput = () => { RASCUNHOS.set(q.id, texto.value); conta.textContent = texto.value.length + ' / ' + MAX; botao.disabled = !texto.value.trim(); };
  const acoes = confirma
    ? el('div', {class: 'pg-acoes pg-confirma'}, el('span', null, 'Enviar esta resposta? Depois não dá para enviar outra.'),
        el('button', {type: 'button', class: 'primario', disabled: envia, onclick: () => enviar(q)}, envia ? 'Enviando…' : 'Confirmar envio'),
        el('button', {type: 'button', disabled: envia, onclick: () => { CONFIRMANDO.delete(q.id); desenhar(); }}, 'Voltar'))
    : el('div', {class: 'pg-acoes'}, conta, botao);
  return [texto, ...caixaSugestao(q, texto, envia || confirma), acoes];
}
// ---------- resposta sugerida pela IA (só preenche a caixa; quem envia é você) ----------
const NOMES_ESCOPO = [['sku', 'Este produto (SKU)'], ['familia', 'Toda a família'], ['geral', 'Todos os produtos'], ['agora', 'Só esta resposta (não guardar)']];
function caixaSugestao(q, texto, travado){
  const s = SUGESTOES.get(q.id), pedindo = PEDINDO.has(q.id);
  const botao = el('button', {type: 'button', class: 'pg-chip', disabled: travado || pedindo || !IA_LIGADA,
    title: IA_LIGADA ? 'A IA lê o anúncio, a planilha e o que já aprendeu e escreve um rascunho. Nada é enviado ao Mercado Livre.' : 'A IA ainda não foi ligada: falta a chave EXP_GEMINI_KEY no Render.',
    onclick: () => sugerir(q)}, pedindo ? 'Pensando…' : (s ? '✦ Sugerir de novo' : '✦ Ver resposta sugerida'));
  const caixa = el('div', {class: 'pg-sugestao', role: 'status'}, el('b', {class: 'pg-ia-titulo'}, 'Resposta IA'));
  if (!IA_LIGADA) caixa.append(el('p', {class: 'suave pequeno'}, 'A IA ainda não foi ligada (falta a chave no Render).'));
  else if (pedindo) caixa.append(el('p', {class: 'suave pequeno'}, 'A IA está lendo o anúncio e escrevendo o rascunho…'));
  else if (s && s.erro) caixa.append(el('p', {class: 'erro pequeno'}, s.erro));
  else if (s) {
    if (s.resposta) caixa.append(el('p', null, s.resposta), el('small', {class: 'suave'}, 'Rascunho da IA: leia e confira antes de enviar.'));
    if (s.falta) caixa.append(el('p', {class: 'pg-falta pequeno'}, (s.resposta ? 'Confira: ' : 'Falta uma informação: ') + s.falta));
    for (const a of s.avisos || []) caixa.append(el('p', {class: 'pg-falta pequeno'}, a));
    const usou = [];
    if (s.orientacoes.length) usou.push(s.orientacoes.length + (s.orientacoes.length === 1 ? ' orientação sua' : ' orientações suas'));
    if (s.exemplos) usou.push(s.exemplos + (s.exemplos === 1 ? ' resposta parecida' : ' respostas parecidas'));
    if (s.tokens) usou.push(s.tokens.toLocaleString('pt-BR') + ' tokens');
    if (usou.length) caixa.append(el('small', {class: 'suave'}, 'Usou ' + usou.join(' · ')));
  } else caixa.append(el('p', {class: 'suave pequeno'}, 'Clique em "Ver resposta sugerida" para a IA escrever um rascunho.'));
  const usar = s && s.resposta && !pedindo ? el('button', {type: 'button', disabled: travado, onclick: () => { RASCUNHOS.set(q.id, s.resposta); RASCUNHO_IA.set(q.id, s.resposta); desenhar(); }}, 'Usar esta resposta') : null;
  caixa.append(el('div', {class: 'pg-chips'}, botao, usar));
  if (s && !pedindo) caixa.append(...caixaOrientar(q, s, travado));
  return [caixa, painelConhecimento(q)];
}
// O operador ensina: a IA refaz o rascunho e guarda a orientação na aba "Aprendizado IA" da planilha.
function caixaOrientar(q, s, travado){
  const campo = el('textarea', {class: 'pg-texto', rows: 2, maxLength: 600, disabled: travado, value: ORIENTACOES.get(q.id) || '', ariaLabel: 'Orientação para a IA',
    placeholder: s.falta && !s.resposta ? 'Escreva só a informação que falta. Ex.: acompanha 2 parafusos' : 'O que a IA deve corrigir ou saber? Ex.: esta manta não vem com cola'});
  campo.dataset.campo = 'o' + q.id;
  const escopo = el('select', {disabled: travado, ariaLabel: 'Vale para', onchange: () => ESCOPOS.set(q.id, escopo.value)}, ...NOMES_ESCOPO.map(([v, n]) => el('option', {value: v, selected: v === (ESCOPOS.get(q.id) || 'sku')}, n)));
  const refazer = el('button', {type: 'button', disabled: travado || !campo.value.trim(), onclick: () => sugerir(q, campo.value.trim(), escopo.value, s.resposta || '')}, 'Ensinar e refazer');
  campo.oninput = () => { ORIENTACOES.set(q.id, campo.value); refazer.disabled = !campo.value.trim(); };
  const partes = [el('b', {class: 'pg-ia-titulo'}, 'Ensinar a IA'), campo, el('div', {class: 'pg-chips'}, el('label', {class: 'inline-campo'}, 'Vale para', escopo), refazer)];
  if (s.guardada) partes.push(el('p', {class: 'pequeno pg-guardada'}, '✓ Orientação guardada (' + s.guardada.escopo + '). A IA vai usar nas próximas perguntas.'));
  if (s.orientacoes && s.orientacoes.length) partes.push(el('details', {class: 'pequeno'}, el('summary', null, 'O que a IA já aprendeu para este produto (' + s.orientacoes.length + ')'),
    ...s.orientacoes.map(o => el('p', {class: 'pg-aprendida'}, el('span', null, '[' + o.escopo + '] ' + o.texto), el('button', {type: 'button', class: 'pg-chip', onclick: ev => esquecer(q, s, o, ev.target)}, 'Esquecer')))));
  return partes;
}
async function esquecer(q, s, o, botao){
  botao.disabled = true; botao.textContent = 'Esquecendo…';
  try { await json('/api/perguntas/esquecer', {id: o.id}); s.orientacoes = s.orientacoes.filter(x => x.id !== o.id); if (s.guardada && s.guardada.id === o.id) s.guardada = null; }
  catch (e) { mensagem(e.message); }
  desenhar(); carregarPlacar();
}
async function carregarPlacar(){
  if (!IA_LIGADA) return;
  try {
    const d = await jsonLeitura('/api/perguntas/aprendizado', {});
    $('pPlacar').textContent = 'Memória da IA: ' + d.orientacoes + (d.orientacoes === 1 ? ' orientação guardada' : ' orientações guardadas')
      + (d.rascunhos_usados ? '. Dos últimos ' + d.rascunhos_usados + ' rascunhos usados, ' + d.sem_mudanca + ' foram enviados sem mudança.' : '.');
  } catch (e) { $('pPlacar').textContent = e.message; }
}
// ---------- dados do SKU na planilha de conhecimento (só leitura: para mudar, edite a planilha) ----------
async function carregarConhecimento(skus){
  const faltam = skus.filter(s => !CONHEC.has(s));
  if (!faltam.length) return;
  try {
    const d = await json('/api/conhecimento/ler', {skus: faltam});
    faltam.forEach(s => CONHEC.set(s, d.skus[s] || {encontrado: false}));
  } catch (e) { faltam.forEach(s => CONHEC.set(s, {erro: e.message})); }
  desenhar();
}
function painelConhecimento(q){
  const skus = (q.item && q.item.skus) || [], aberto = CONHEC_ABERTO.has(q.id);
  const botao = el('button', {type: 'button', class: 'pg-chip', ariaExpanded: String(aberto), onclick: () => {
    if (CONHEC_ABERTO.has(q.id)) CONHEC_ABERTO.delete(q.id); else { CONHEC_ABERTO.add(q.id); carregarConhecimento(skus.slice(0, 1)); }
    desenhar(); }}, (aberto ? '▾ ' : '▸ ') + 'O que a planilha diz deste SKU');
  const c = el('div', {class: 'pg-ficha'}, botao);
  if (!aberto) return c;
  if (!CONHEC_LIGADO) { c.append(el('p', {class: 'suave pequeno'}, 'A planilha de conhecimento ainda não está ligada (faltam EXP_CONHECIMENTO_URL e EXP_CONHECIMENTO_KEY no Render).')); return c; }
  if (!skus.length) { c.append(el('p', {class: 'suave pequeno'}, 'Este anúncio não tem SKU cadastrado.')); return c; }
  const sku = CONHEC_ESCOLHA.get(q.id) && skus.includes(CONHEC_ESCOLHA.get(q.id)) ? CONHEC_ESCOLHA.get(q.id) : skus[0];
  if (skus.length > 1) {
    const sel = el('select', {ariaLabel: 'SKU', onchange: () => { CONHEC_ESCOLHA.set(q.id, sel.value); carregarConhecimento([sel.value]); desenhar(); }}, ...skus.map(s => el('option', {value: s, selected: s === sku}, s)));
    c.append(el('label', {class: 'inline-campo'}, 'SKU', sel));
  } else c.append(el('p', {class: 'suave pequeno'}, 'SKU ' + sku));
  const f = CONHEC.get(sku);
  if (!f) { c.append(el('p', {class: 'suave pequeno'}, 'Lendo a planilha…')); return c; }
  if (f.erro) { c.append(el('p', {class: 'erro pequeno'}, f.erro), el('button', {type: 'button', onclick: () => { CONHEC.delete(sku); carregarConhecimento([sku]); desenhar(); }}, 'Tentar de novo')); return c; }
  if (!f.encontrado) { c.append(el('p', {class: 'aviso'}, 'Este SKU não está na aba "Informações por sku" da planilha. A IA vai usar só o anúncio e as regras gerais. Cadastre o SKU lá para melhorar as respostas.')); return c; }
  c.append(el('p', {class: 'pequeno'}, el('b', null, 'Família: '), f.familia || '(sem família)'));
  c.append(el('div', {class: 'pg-sugestao'}, el('b', {class: 'pg-ia-titulo'}, 'Regras especiais do SKU'), el('p', {class: 'pequeno'}, f.regras_especiais || '(vazio)')));
  if (f.base_encontrada && f.base.length) c.append(el('div', {class: 'pg-sugestao'}, el('b', {class: 'pg-ia-titulo'}, 'Base de conhecimento da família'), ...f.base.map(b => el('p', {class: 'pequeno'}, el('b', null, b.topico + ': '), b.texto))));
  else c.append(el('p', {class: 'aviso'}, 'Não achei a família "' + (f.familia || '') + '" na aba "Base de Conhecimento" (o título da coluna precisa ter o mesmo nome).'));
  c.append(el('p', {class: 'suave pequeno'}, 'Para mudar estas informações, edite a planilha. O site não altera nada nela.'));
  return c;
}
async function sugerir(q, orientacao, escopo, anterior){
  if (PEDINDO.has(q.id)) return;
  const antes = SUGESTOES.get(q.id);
  PEDINDO.add(q.id); SUGESTOES.delete(q.id); desenhar();
  try {
    const s = await json('/api/perguntas/sugerir', {conta: q.conta, pergunta: q.id, orientacao: orientacao || '', escopo: escopo || 'sku', anterior: anterior || ''});
    SUGESTOES.set(q.id, s);
    if (s.item && !q.item) q.item = s.item;   // a lista não tinha conseguido ler este anúncio
    if (orientacao) { ORIENTACOES.delete(q.id); if (s.guardada) carregarPlacar(); }
  } catch (e) { SUGESTOES.set(q.id, {erro: e.message, orientacoes: (antes && antes.orientacoes) || [], resposta: '', falta: ''}); }
  PEDINDO.delete(q.id); desenhar();
}
async function enviar(q){
  if (ENVIANDO.has(q.id)) return;
  ENVIANDO.add(q.id); desenhar();
  try {
    const r = await json('/api/perguntas/responder', {conta: q.conta, pergunta: q.id, texto: RASCUNHOS.get(q.id) || '', confirmacao: CONFIRMACAO});
    RETORNOS.set(q.id, r);
    if (r.resposta) { q.resposta = r.resposta; q.situacao = 'ANSWERED'; }
    if (r.status === 'OK') { RASCUNHOS.delete(q.id); SUGESTOES.delete(q.id); aprender(q, r); }
  } catch (e) {
    RETORNOS.set(q.id, {status: 'ERRO', mensagem: e.message + ' Atualize a lista antes de tentar de novo, para não responder duas vezes.'});
  }
  ENVIANDO.delete(q.id); CONFIRMANDO.delete(q.id); desenhar();
}
// Depois do envio confirmado: a resposta vira experiência para as próximas perguntas. Se falhar, o envio continua valendo.
async function aprender(q, retorno){
  if (!IA_LIGADA) return;
  try { await json('/api/perguntas/aprender', {conta: q.conta, pergunta: q.id, rascunho: RASCUNHO_IA.get(q.id) || ''}); retorno.mensagem += ' A IA guardou esta resposta como exemplo.'; carregarPlacar(); }
  catch (e) { retorno.mensagem += ' (A IA não guardou esta resposta como exemplo: ' + e.message + ')'; }
  RASCUNHO_IA.delete(q.id); desenhar();
}
function visao(expandida){
  EXPANDIDA = expandida; $('pExpandida').classList.toggle('on', expandida); $('pColapsada').classList.toggle('on', !expandida); desenhar();
}
$('pExpandida').onclick = () => visao(true);
$('pColapsada').onclick = () => visao(false);
$('pAtualizar').onclick = carregar;
$('pDias').onchange = () => { desenhar(); completar(BUSCA_ATUAL, []); };
$('pSituacao').onchange = carregar;
$('pConta').onchange = desenhar;
$('pOrdem').onchange = desenhar;
$('pBusca').oninput = desenhar;
carregarPrazos(); carregar(); carregarPlacar();
