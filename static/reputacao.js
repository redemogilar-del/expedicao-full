"use strict";
// Aba Reputação: só leitura. O que precisa de atenção vem primeiro (o servidor já manda em ordem).
const $ = id => document.getElementById(id);
const el = (tag, props, ...filhos) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) { if (k === 'class') e.className = v; else e[k] = v; }
  for (const f of filhos) if (f !== null && f !== undefined) e.append(f instanceof Node ? f : String(f));
  return e;
};
const NOMES = {ok: 'Está bem', atencao: 'Atenção', problema: 'Fora do esperado', sem_dados: 'Sem dados'};

function mensagem(t){ const m = $('rMsg'); m.textContent = t || ''; m.hidden = !t; }

async function ler(forcar){
  mensagem(''); $('rAtualizar').disabled = true; $('rQuando').textContent = 'Lendo as lojas…';
  try {
    let r = await fetch('/api/reputacao/ler', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({forcar: !!forcar})});
    if (r.status === 401) { location.href = '/login'; return; }
    let d = null; try { d = await r.json(); } catch (e) {}
    if (!r.ok || !d || d.ok === false) throw new Error((d && d.error) || ('Erro ' + r.status + '. O servidor pode estar acordando; tente de novo em 1 minuto.'));
    desenhar(d);
    $('rQuando').textContent = 'Lido às ' + new Date().toLocaleTimeString('pt-BR', {hour: '2-digit', minute: '2-digit'});
  } catch (e) { mensagem(e.message); $('rQuando').textContent = ''; }
  finally { $('rAtualizar').disabled = false; }
}

function desenhar(d){
  const res = $('rResumo'); res.hidden = false; res.replaceChildren();
  const ruins = d.lojas.filter(l => l.situacao !== 'ok');
  if (!ruins.length) res.append(el('p', {class: 'rp-tudo-ok'}, 'Todas as lojas estão bem hoje.'));
  else {
    res.append(el('p', {class: 'rp-alerta'}, ruins.length === 1 ? '1 loja precisa de atenção:' : ruins.length + ' lojas precisam de atenção:'));
    const ul = el('ul');
    for (const l of ruins) ul.append(el('li', null, el('b', null, l.loja), ' — ' + l.resumo + (l.motivo ? ' (' + l.motivo + ')' : '')));
    res.append(ul);
  }
  const box = $('rLojas'); box.replaceChildren();
  for (const l of d.lojas) {
    const c = el('section', {class: 'cartao rp-loja rp-' + l.situacao});
    c.append(el('h2', null, l.loja + ' ', el('small', {class: 'suave'}, l.plataforma)),
             el('p', {class: 'rp-situacao'}, el('span', {class: 'rp-etiqueta rp-' + l.situacao}, NOMES[l.situacao] || l.situacao), ' ' + l.resumo));
    if (l.motivo) c.append(el('p', {class: 'suave pequeno'}, l.motivo));
    if (l.itens.length) {
      const t = el('table', {class: 'rp-tabela'});
      for (const i of l.itens) t.append(el('tr', {class: 'rp-' + i.situacao},
        el('td', null, i.nome), el('td', {class: 'rp-valor'}, i.valor === null ? 'Sem dados' : i.valor), el('td', {class: 'suave pequeno'}, i.detalhe || '')));
      c.append(t);
    }
    box.append(c);
  }
}

$('rAtualizar').onclick = () => ler(true);
ler(false);
