/* =========================================================================
   Painel didático da catraca universitária.
   - Envia as requisições (catraca e secretaria) para o ALB.
   - Lê os eventos de rastreamento (/_trace) e anima o caminho no diagrama.
   - Mostra o conteúdo dos "DynamoDB" de cada serviço.
   ========================================================================= */

// ---------- nós do diagrama (posição = centro) ----------
const NOS = {
  cliente:            { x: 80,   y: 280, t: "Navegador",   s: "catraca / secretaria" },
  alb:                { x: 250,  y: 280, t: "ALB",         s: "load balancer" },
  "acesso-A":         { x: 450,  y: 130, t: "Acesso A",    s: "EC2 · Zona A" },
  "acesso-B":         { x: 450,  y: 250, t: "Acesso B",    s: "EC2 · Zona B" },
  cadastro:           { x: 450,  y: 400, t: "Cadastro",    s: "EC2" },
  financeiro:         { x: 450,  y: 510, t: "Financeiro",  s: "EC2" },
  "db-elegibilidade": { x: 640,  y: 60,  t: "Elegibilidade", s: "DynamoDB", db: true },
  "db-alunos":        { x: 270,  y: 440, t: "Alunos",      s: "DynamoDB", db: true },
  "db-mensalidades":  { x: 270,  y: 545, t: "Mensalidades", s: "DynamoDB", db: true },
  barramento:         { x: 820,  y: 300, t: "Barramento",  s: "SNS + SQS", w: 212, h: 250 },
  registro:           { x: 1010, y: 190, t: "Registro",    s: "EC2" },
  "db-passagens":     { x: 1010, y: 70,  t: "Passagens / Ocupacao", s: "DynamoDB", db: true, w: 160 },
  notificacao:        { x: 1010, y: 420, t: "Notificação", s: "EC2" },
};
const ARESTAS = [
  ["cliente", "alb"], ["alb", "acesso-A"], ["alb", "acesso-B"], ["alb", "cadastro"], ["alb", "financeiro"],
  ["acesso-A", "db-elegibilidade"], ["acesso-B", "db-elegibilidade"],
  ["cadastro", "db-alunos"], ["financeiro", "db-mensalidades"],
  ["acesso-A", "barramento"], ["acesso-B", "barramento"], ["cadastro", "barramento"], ["financeiro", "barramento"],
  ["barramento", "registro"], ["barramento", "notificacao"], ["registro", "db-passagens"],
];
const FILAS = ["fila-acesso", "fila-registro", "fila-notificacao"];
const SERVICOS = ["acesso-A", "acesso-B", "cadastro", "financeiro", "barramento", "registro", "notificacao"];

// ---------- tipos de passo ----------
const TIPOS = {
  http:         { rotulo: "HTTP",            cor: "--http" },
  resposta:     { rotulo: "Resposta",        cor: "--resposta" },
  "db-leitura": { rotulo: "Banco · leitura", cor: "--db-leitura" },
  "db-escrita": { rotulo: "Banco · escrita", cor: "--db-escrita" },
  publicar:     { rotulo: "Evento",          cor: "--evento" },
  fila:         { rotulo: "Fila",            cor: "--evento" },
  consumir:     { rotulo: "Fila",            cor: "--evento" },
  decisao:      { rotulo: "Lógica",          cor: "--decisao" },
  erro:         { rotulo: "Erro",            cor: "--erro" },
};
const corDe = (tipo) =>
  getComputedStyle(document.documentElement).getPropertyValue((TIPOS[tipo] || TIPOS.decisao).cor).trim();

// metadados das tabelas (dono, chave de partição e de ordenação)
const TABELAS = {
  Elegibilidade: { dono: "Acesso", pk: "cartaoId" },
  Alunos:        { dono: "Cadastro", pk: "alunoId" },
  Mensalidades:  { dono: "Financeiro", pk: "alunoId", sk: "competencia" },
  Passagens:     { dono: "Registro", pk: "alunoId", sk: "dataHoraCatraca" },
  Ocupacao:      { dono: "Registro", pk: "predioShard" },
};
const CATRACAS = { "Bloco A": "BLA-01", "Bloco B": "BLB-01", "Biblioteca": "BIB-01" };

// ---------- estado ----------
const estado = {
  alunos: [],
  traces: {},          // trace_id -> { eventos: [], inicio, acao, resultado }
  ordemTraces: [],
  ultimoId: 0,
  sel: null,           // trace selecionado
  mostrados: new Set(),
  numPasso: 0,
  saude: {},
  abaSel: "Elegibilidade",
  tabelas: {},
  assinaturas: {},     // tabela -> { chave: json } (para detectar mudanças)
  mudou: new Set(),
};

const $ = (s) => document.querySelector(s);
const el = (tag, attrs = {}, ...filhos) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  for (const f of filhos) if (f != null) e.append(f);
  return e;
};
const svgEl = (tag, attrs = {}) => {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
};
const velocidade = () => Number($("#velocidade").value);

// ---------- chamadas ao ALB ----------
async function api(metodo, caminho, corpo, rastrear = true) {
  const headers = { "Content-Type": "application/json" };
  if (!rastrear) headers["X-Sem-Trace"] = "1";
  try {
    const r = await fetch(caminho, { method: metodo, headers, body: corpo ? JSON.stringify(corpo) : undefined });
    let json = null;
    try { json = await r.json(); } catch (_) { /* sem corpo */ }
    return { status: r.status, json, trace: r.headers.get("X-Trace-Id") };
  } catch (e) {
    return { status: 0, json: { erro: "ALB inacessível" }, trace: null };
  }
}

// =========================================================================
// Diagrama
// =========================================================================
function desenharDiagrama() {
  const svg = $("#diagrama");
  const gArestas = svgEl("g");
  for (const [a, b] of ARESTAS) {
    const l = svgEl("line", { x1: NOS[a].x, y1: NOS[a].y, x2: NOS[b].x, y2: NOS[b].y, class: "aresta" });
    l.dataset.chave = [a, b].sort().join("|");
    gArestas.append(l);
  }
  svg.append(gArestas);

  for (const [id, n] of Object.entries(NOS)) {
    const g = svgEl("g", { class: "no" + (n.db ? " db" : ""), id: "no-" + id });
    const w = n.w || (n.db ? 140 : 130), h = n.h || 56;
    const x0 = n.x - w / 2, y0 = n.y - h / 2;
    if (n.db) {
      const e = 8;
      g.append(svgEl("path", {
        class: "corpo",
        d: `M${x0} ${y0 + e} a${w / 2} ${e} 0 0 1 ${w} 0 v${h - e} a${w / 2} ${e} 0 0 1 ${-w} 0 z`,
      }));
      g.append(svgEl("path", { d: `M${x0} ${y0 + e} a${w / 2} ${e} 0 0 0 ${w} 0`, fill: "none", stroke: "#c3c8d0", "stroke-width": 1.5 }));
      g.append(texto(n.x, n.y + 8, n.t));
      g.append(texto(n.x, n.y + 23, n.s, "sub"));
    } else {
      g.append(svgEl("rect", { x: x0, y: y0, width: w, height: h, rx: 8 }));
      if (id === "barramento") {
        g.append(texto(n.x, y0 + 28, n.t));
        g.append(texto(n.x, y0 + 45, n.s, "sub"));
        FILAS.forEach((f, i) => {
          const y = y0 + 85 + i * 34;
          g.append(svgEl("line", { x1: x0 + 12, x2: x0 + w - 12, y1: y - 18, y2: y - 18, stroke: "#eceef1" }));
          const t = texto(x0 + 14, y, f, "fila-txt");
          g.append(t);
          const c = texto(x0 + w - 14, y, "0", "fila-txt fila-cont");
          c.setAttribute("style", "text-anchor:end");
          c.id = "cont-" + f;
          g.append(c);
        });
        g.append(texto(n.x, y0 + h - 34, "tópicos: passagens,", "sub"));
        g.append(texto(n.x, y0 + h - 19, "cadastro, financeiro", "sub"));
      } else {
        g.append(texto(n.x, n.y - 2, n.t));
        g.append(texto(n.x, n.y + 15, n.s, "sub"));
      }
    }
    svg.append(g);
  }
  svg.append(svgEl("g", { id: "camada-pacotes" }));

  // legenda
  const vistos = new Set();
  for (const [tipo, info] of Object.entries(TIPOS)) {
    if (vistos.has(info.rotulo)) continue;
    vistos.add(info.rotulo);
    const i = el("i"); i.style.background = corDe(tipo);
    $("#legenda").append(el("span", {}, i, info.rotulo));
  }
}

function texto(x, y, t, classe = "") {
  const e = svgEl("text", { x, y, class: classe });
  e.textContent = t;
  return e;
}

function destacar(id, cor, ms) {
  const g = document.getElementById("no-" + id);
  if (!g) return;
  g.style.setProperty("--cor-ativa", cor);
  g.classList.add("ativo");
  clearTimeout(g._t);
  g._t = setTimeout(() => g.classList.remove("ativo"), ms);
}

function destacarAresta(a, b, cor, ms) {
  const l = document.querySelector(`.aresta[data-chave="${[a, b].sort().join("|")}"]`);
  if (!l) return;
  l.style.setProperty("--cor-ativa", cor);
  l.classList.add("ativa");
  clearTimeout(l._t);
  l._t = setTimeout(() => l.classList.remove("ativa"), ms);
}

/** Anima um "pacote" (bolinha) de um nó para outro. ida_e_volta para leituras/escritas no banco. */
function animarPacote(de, para, cor, duracao, idaEVolta) {
  const A = NOS[de], B = NOS[para];
  if (!A || !B) return;
  const p = svgEl("circle", { r: 8, fill: cor, class: "pacote" });
  $("#camada-pacotes").append(p);
  const inicio = performance.now();
  function passo(agora) {
    let f = Math.min(1, (agora - inicio) / duracao);
    let k = idaEVolta ? (f < 0.5 ? f * 2 : 2 - f * 2) : f;
    k = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2; // suavização
    p.setAttribute("cx", A.x + (B.x - A.x) * k);
    p.setAttribute("cy", A.y + (B.y - A.y) * k);
    if (f < 1) requestAnimationFrame(passo); else p.remove();
  }
  requestAnimationFrame(passo);
}

function animarEvento(ev) {
  const cor = corDe(ev.tipo);
  const dur = Math.max(250, velocidade() * 0.85);
  if (ev.de !== ev.para && NOS[ev.de] && NOS[ev.para]) {
    const idaEVolta = ev.tipo.startsWith("db-");
    animarPacote(ev.de, ev.para, cor, dur, idaEVolta);
    destacarAresta(ev.de, ev.para, cor, dur);
    destacar(ev.de, cor, dur);
    setTimeout(() => destacar(ev.para, cor, dur * 0.6), idaEVolta ? dur * 0.35 : dur * 0.8);
  } else {
    destacar(ev.para || ev.de, cor, dur);
  }
}

// =========================================================================
// Rastreamento: busca eventos e reproduz o trace selecionado
// =========================================================================
async function buscarEventos() {
  const r = await api("GET", "/_trace?desde=" + estado.ultimoId, null, false);
  if (r.status !== 200 || !Array.isArray(r.json)) return;
  let novoTrace = false;
  for (const ev of r.json) {
    estado.ultimoId = Math.max(estado.ultimoId, ev.id);
    let t = estado.traces[ev.trace_id];
    if (!t) {
      t = estado.traces[ev.trace_id] = { id: ev.trace_id, eventos: [], inicio: ev.ts };
      estado.ordemTraces.push(ev.trace_id);
      novoTrace = true;
    }
    t.eventos.push(ev);
    t.inicio = Math.min(t.inicio, ev.ts);
    if (ev.tipo === "http" && ev.de === "cliente") t.acao = descreverAcao(ev);
    if (ev.tipo === "resposta" && ev.para === "cliente") {
      t.resultado = ev.dados && ev.dados.resultado ? ev.dados.resultado : ev.titulo.split(" ")[1];
      novoTrace = true;
    }
  }
  if (novoTrace) renderizarTraces();
}

function descreverAcao(ev) {
  const t = ev.titulo;
  if (t.includes("/acessos")) return ev.dados && ev.dados.sentido === "saida" ? "saída" : "catraca";
  if (t.includes("/matricula")) return "matrícula";
  if (t.includes("/pagar")) return "pagamento";
  if (t.includes("gerar-atraso")) return "atraso";
  return t;
}

function renderizarTraces() {
  const box = $("#traces");
  box.innerHTML = "";
  const ultimos = estado.ordemTraces.slice(-10).reverse();
  for (const id of ultimos) {
    const t = estado.traces[id];
    const r = t.resultado;
    const cls = r === "LIBERADO" || r === "200" || r === "201" ? "r-ok" : r ? "r-no" : "";
    const b = el("button", { class: id === estado.sel ? "sel" : "", title: "Reproduzir de novo",
      onclick: () => selecionarTrace(id) },
      `${t.acao || "…"} `, el("span", { class: cls }, r || ""), ` #${id}`);
    box.append(b);
  }
}

function selecionarTrace(id) {
  estado.sel = id;
  estado.mostrados = new Set();
  estado.numPasso = 0;
  $("#linha-do-tempo").innerHTML = "";
  renderizarTraces();
}

function ordenados(id) {
  return [...(estado.traces[id]?.eventos || [])].sort((a, b) => a.ts - b.ts || a.seq - b.seq);
}

function proximoPasso(instantaneo = false) {
  if (!estado.sel) return false;
  const ev = ordenados(estado.sel).find((e) => !estado.mostrados.has(e.id));
  if (!ev) return false;
  estado.mostrados.add(ev.id);
  mostrarPasso(ev, estado.traces[estado.sel].inicio, !instantaneo);
  return true;
}

function laco() {
  const andou = proximoPasso();
  setTimeout(laco, andou ? velocidade() : 150);
}

function mostrarPasso(ev, inicio, animar) {
  const lista = $("#linha-do-tempo");
  const info = TIPOS[ev.tipo] || TIPOS.decisao;
  const cor = corDe(ev.tipo);
  const nome = (n) => (NOS[n] ? NOS[n].t : n);
  estado.numPasso += 1;

  const li = el("li", { class: "passo" },
    el("span", { class: "n" }, String(estado.numPasso)),
    el("div", {},
      el("div", { class: "cab" },
        el("span", { class: "tag" }, info.rotulo),
        el("span", { class: "rota" }, ev.de === ev.para ? nome(ev.de) : `${nome(ev.de)} → ${nome(ev.para)}`),
        el("span", { class: "t" }, `+${(ev.ts - inicio).toFixed(1)} ms`)),
      el("div", { class: "titulo" }, ev.titulo),
      ev.explicacao ? el("div", { class: "exp" }, ev.explicacao) : null,
      ev.dados != null ? el("details", {}, el("summary", {}, "ver dados"),
        el("pre", {}, JSON.stringify(ev.dados, null, 2))) : null));
  li.style.setProperty("--cor", cor);
  lista.append(li);

  if (ev.tipo === "resposta" && ev.para === "cliente") {
    lista.append(el("li", { class: "divisor" },
      `✔ O cliente recebeu a resposta em ${(ev.ts - inicio).toFixed(1)} ms. ` +
      "Daqui para baixo tudo acontece em segundo plano (assíncrono), pelas filas."));
  }
  lista.scrollTop = lista.scrollHeight;

  if (animar) animarEvento(ev);
  if (ev.tipo.startsWith("db-") && ev.dados && ev.dados.tabela && TABELAS[ev.dados.tabela]) {
    estado.abaSel = ev.dados.tabela;
    renderizarAbas();
    renderizarTabela();
  }
}

// =========================================================================
// Catraca e secretaria
// =========================================================================
async function carregarAlunos() {
  const r = await api("GET", "/api/alunos", null, false);
  if (r.status !== 200) return;
  estado.alunos = r.json;
  const sel = $("#aluno");
  const atual = sel.value;
  sel.innerHTML = "";
  for (const a of r.json) {
    sel.append(el("option", { value: a.alunoId }, `${a.nome} (${a.cartoes[0]})`));
  }
  if (atual) sel.value = atual;
  renderizarSecretaria();
}

const alunoSel = () => estado.alunos.find((a) => a.alunoId === $("#aluno").value);

async function passar(sentido) {
  const aluno = alunoSel();
  if (!aluno) return;
  const predio = $("#predio").value;
  const visor = $("#visor");
  visor.className = "visor";
  visor.textContent = "Validando…";
  const r = await api("POST", "/api/acessos", {
    cartaoId: aluno.cartoes[0], catracaId: CATRACAS[predio], predio, sentido,
  });
  if (r.trace) selecionarTrace(r.trace);
  if (r.status === 200) {
    const ok = r.json.resultado === "LIBERADO";
    visor.className = "visor " + (ok ? "liberado" : "negado");
    visor.innerHTML = "";
    visor.append(r.json.resultado, el("small", {}, `${r.json.mensagem} · atendido por ${r.json.atendido_por}`));
  } else {
    visor.className = "visor negado";
    visor.innerHTML = "";
    visor.append(`HTTP ${r.status}`, el("small", {}, (r.json && r.json.erro) || "falha"));
  }
}

async function renderizarSecretaria() {
  const box = $("#secretaria");
  const aluno = alunoSel();
  if (!aluno) { box.textContent = "Carregando…"; return; }
  const r = await api("GET", "/api/mensalidades/" + aluno.alunoId, null, false);
  const mensalidades = r.status === 200 ? r.json : [];
  const hoje = new Date().toISOString().slice(0, 10);
  const ativa = aluno.situacaoMatricula === "ativa";

  box.innerHTML = "";
  box.append(el("div", { class: "linha" },
    el("span", {}, el("b", {}, aluno.nome), el("br"), el("small", {}, aluno.curso)),
    el("span", { class: "selo " + (ativa ? "ok" : "ruim") }, ativa ? "matrícula ativa" : "trancada")));

  for (const m of mensalidades.sort((a, b) => a.competencia.localeCompare(b.competencia))) {
    const atrasada = m.status === "aberta" && m.vencimento < hoje;
    const selo = m.status === "paga" ? ["ok", "paga"] : atrasada ? ["ruim", "atrasada"] : ["neutro", "a vencer"];
    box.append(el("div", { class: "linha" },
      el("span", {}, `${m.competencia} · vence ${m.vencimento.split("-").reverse().join("/")}`),
      el("span", {}, el("span", { class: "selo " + selo[0] }, selo[1]), " ",
        m.status === "aberta"
          ? el("button", { class: "pequeno", onclick: () => acaoSecretaria("POST",
              `/api/mensalidades/${aluno.alunoId}/${m.competencia}/pagar`) }, "Pagar")
          : null)));
  }

  box.append(el("div", { class: "acoes" },
    el("button", { class: "pequeno", onclick: () => acaoSecretaria("POST",
      `/api/alunos/${aluno.alunoId}/matricula`, { ativa: !ativa }) },
      ativa ? "Trancar matrícula" : "Reativar matrícula"),
    el("button", { class: "pequeno", onclick: () => acaoSecretaria("POST",
      `/api/mensalidades/${aluno.alunoId}/gerar-atraso`) }, "Lançar mensalidade atrasada")));
}

async function acaoSecretaria(metodo, caminho, corpo) {
  const r = await api(metodo, caminho, corpo);
  if (r.trace) selecionarTrace(r.trace);
  setTimeout(carregarAlunos, 300);
}

// =========================================================================
// Infraestrutura, falhas, ocupação, notificações
// =========================================================================
function montarFalhas() {
  const ul = $("#falhas");
  for (const s of SERVICOS) {
    const b = el("button", { class: "pequeno", id: "btn-falha-" + s, onclick: () => alternarFalha(s) }, "Derrubar");
    ul.append(el("li", {}, el("span", { class: "ponto", id: "ponto-" + s }), el("span", { class: "nome" }, s), b));
  }
}

async function alternarFalha(s) {
  const derrubar = estado.saude[s] !== false;
  await fetch("/painel/falha/" + s, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ativa: derrubar }),
  });
  estado.saude[s] = !derrubar;
  atualizarSaude();
}

function atualizarSaude() {
  for (const s of SERVICOS) {
    const ok = estado.saude[s] !== false;
    $("#ponto-" + s).className = "ponto " + (ok ? "ok" : "fora");
    $("#btn-falha-" + s).textContent = ok ? "Derrubar" : "Religar";
    document.getElementById("no-" + s)?.classList.toggle("fora", !ok);
  }
}

async function buscarInfra() {
  const r = await api("GET", "/painel/infra", null, false);
  if (r.status !== 200) return;
  estado.saude = r.json.saude;
  atualizarSaude();
  for (const f of FILAS) {
    const q = r.json.filas[f];
    const c = document.getElementById("cont-" + f);
    if (!c || !q) continue;
    const total = q.visiveis + q.em_voo;
    c.textContent = `${total} msg${q.dlq ? ` · DLQ ${q.dlq}` : ""}`;
    c.classList.toggle("cheia", total > 0 || q.dlq > 0);
  }
}

async function buscarOcupacao() {
  const r = await api("GET", "/api/ocupacao", null, false);
  const box = $("#ocupacao");
  if (r.status !== 200) { box.innerHTML = '<p class="dica">Registro fora do ar (503).</p>'; return; }
  box.innerHTML = "";
  const predios = ["Bloco A", "Bloco B", "Biblioteca"];
  const max = Math.max(5, ...predios.map((p) => r.json[p] || 0));
  for (const p of predios) {
    const n = r.json[p] || 0;
    const barra = el("span"); barra.style.width = (100 * n / max) + "%";
    box.append(el("div", { class: "barra" },
      el("div", {}, el("span", {}, p), el("b", {}, `${n} pessoa${n === 1 ? "" : "s"}`)),
      el("div", { class: "trilho" }, barra)));
  }
}

async function buscarNotificacoes() {
  const r = await api("GET", "/api/notificacoes", null, false);
  const ul = $("#notificacoes");
  if (r.status !== 200) return;
  ul.innerHTML = "";
  if (!r.json.length) ul.append(el("li", { class: "vazio" }, "Nenhuma ainda."));
  for (const n of r.json.slice(0, 8)) ul.append(el("li", {}, el("b", {}, `${n.quando} · ${n.para}`), n.texto));
}

// =========================================================================
// Inspetor das tabelas (DynamoDB)
// =========================================================================
async function buscarTabelas() {
  const r = await api("GET", "/painel/tabelas", null, false);
  if (r.status !== 200) return;
  for (const [nome, itens] of Object.entries(r.json)) {
    const meta = TABELAS[nome];
    if (!meta) continue;
    const chave = (i) => String(i[meta.pk]) + (meta.sk ? "#" + i[meta.sk] : "");
    const anterior = estado.assinaturas[nome];
    const atual = {};
    const alteradas = new Set();
    for (const i of itens) {
      const k = chave(i), j = JSON.stringify(i);
      atual[k] = j;
      if (anterior && anterior[k] !== j) alteradas.add(k);
    }
    estado.assinaturas[nome] = atual;
    estado.tabelas[nome] = { itens, alteradas };
    if (alteradas.size && nome !== estado.abaSel) estado.mudou.add(nome);
  }
  renderizarAbas();
  renderizarTabela();
}

function renderizarAbas() {
  const box = $("#abas");
  box.innerHTML = "";
  for (const nome of Object.keys(TABELAS)) {
    const n = estado.tabelas[nome]?.itens.length ?? 0;
    const cls = (nome === estado.abaSel ? "sel " : "") + (estado.mudou.has(nome) ? "mudou" : "");
    box.append(el("button", { class: cls, onclick: () => {
      estado.abaSel = nome; estado.mudou.delete(nome); renderizarAbas(); renderizarTabela();
    } }, nome, " ", el("small", {}, `(${n})`)));
  }
}

function renderizarTabela() {
  const box = $("#tabela");
  const nome = estado.abaSel;
  const meta = TABELAS[nome];
  const dados = estado.tabelas[nome];
  estado.mudou.delete(nome);
  const rolagem = [box.scrollTop, box.scrollLeft];
  box.innerHTML = "";
  box.append(el("div", { class: "info" },
    `Dono: serviço de ${meta.dono} · chave de partição: ${meta.pk}` + (meta.sk ? ` · chave de ordenação: ${meta.sk}` : "")));
  if (!dados || !dados.itens.length) { box.append(el("p", { class: "dica" }, "Tabela vazia.")); return; }

  let itens = dados.itens;
  if (nome === "Passagens") itens = [...itens].sort((a, b) => b.dataHora.localeCompare(a.dataHora)).slice(0, 40);
  const colunas = [meta.pk, ...(meta.sk ? [meta.sk] : [])];
  for (const i of itens) for (const k of Object.keys(i)) if (!colunas.includes(k)) colunas.push(k);

  const thead = el("tr", {}, ...colunas.map((c) =>
    el("th", { class: c === meta.pk ? "pk" : c === meta.sk ? "sk" : "" }, c)));
  const linhas = itens.map((i) => {
    const k = String(i[meta.pk]) + (meta.sk ? "#" + i[meta.sk] : "");
    return el("tr", { class: dados.alteradas.has(k) ? "piscar" : "" }, ...colunas.map((c) => {
      const v = i[c];
      const txt = v === undefined ? "" : Array.isArray(v) ? v.join(", ") : String(v);
      return el("td", { class: v === true ? "v-true" : v === false ? "v-false" : "" }, txt);
    }));
  });
  box.append(el("table", {}, el("thead", {}, thead), el("tbody", {}, ...linhas)));
  [box.scrollTop, box.scrollLeft] = rolagem;
  dados.alteradas = new Set(); // pisca só uma vez
}

// =========================================================================
// Início
// =========================================================================
function iniciar() {
  desenharDiagrama();
  montarFalhas();
  const vel = $("#velocidade");
  const txt = () => ($("#velocidade-txt").textContent = `${vel.value} ms`);
  vel.addEventListener("input", txt); txt();

  $("#entrar").addEventListener("click", () => passar("entrada"));
  $("#sair").addEventListener("click", () => passar("saida"));
  $("#aluno").addEventListener("change", renderizarSecretaria);
  $("#mostrar-tudo").addEventListener("click", () => { while (proximoPasso(true)); });

  carregarAlunos();
  setInterval(buscarEventos, 250);
  setInterval(buscarInfra, 1000);
  setInterval(buscarOcupacao, 1500);
  setInterval(buscarNotificacoes, 1500);
  setInterval(buscarTabelas, 1500);
  buscarInfra(); buscarOcupacao(); buscarNotificacoes(); buscarTabelas();
  laco();
}

iniciar();
