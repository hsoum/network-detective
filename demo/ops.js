// ---------- the network view: the lab drawn in 3D, driven by the same recorded steps as the incident player ----------
// Uses D, S, F, KIND, h, words, sec, pct, beliefAt, costsAt, thresholdFor, leaders, lastPos, go, toggle, refresh, normalise,
// instLabel, armLabel, tauText of the page script, and THREE of the embedded library. Nothing here computes a result:
// positions on the map come from D.network, every number comes from the recorded steps.
const OPS = (function () {
  "use strict";
  const NET = D.network, root = document.getElementById("ops"), stage = document.getElementById("ops-stage");
  const COL = { line: 0x39c6ee, dim: 0x1c5f7a, node: 0x7fe3ff, amber: 0xffb03a, red: 0xff4055, green: 0x3dffa0, white: 0xeafaff, floor: 0x0b3346 };
  const still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let renderer = null, scene = null, camera = null, ok = false, visible = false, raf = 0, lastT = 0, shownKey = "", reveal = true, glow = null;
  const nodes = new Map(), links = new Map(), fx = [];                  // host -> drawn parts, "a|b" -> drawn cable, running animations
  const cam = { yaw: -0.2, pitch: 0.86, dist: 44, drag: null, idle: 0, sway: 0, target: null };

  // ----- where each host stands: users in front, core ring in the middle, server block at the back -----
  function place() {
    const pos = {}, by = role => NET.nodes.filter(n => n.role === role).map(n => n.id).sort();
    const side = id => { const m = id.match(/_(\d)/); return m && m[1] === "2" ? 1 : -1; };
    for (const id of by("pc")) pos[id] = [side(id) * 9, 0.6, 10.5];
    for (const id of by("switch")) pos[id] = [side(id) * 8, 1.1, 7];
    for (const id of by("dist")) pos[id] = [side(id) * 6.5, 1.7, 3.6];
    by("core").forEach((id, i) => { pos[id] = i < 2 ? [(i === 0 ? -1 : 1) * 4.2, 2.4, 0.6] : [0, 2.4, -2.8]; });
    for (const id of by("server_router")) pos[id] = [0, 1.8, -8];
    const hub = by("server_router")[0] || "", fan = NET.links.filter(l => l.includes(hub)).map(l => l[0] === hub ? l[1] : l[0]).filter(id => !pos[id]).sort();
    const front = fan.filter(id => /load_balancer/.test(id)), rest = fan.filter(id => !/load_balancer/.test(id)), half = Math.ceil(rest.length / 2);
    const order = rest.slice(0, half).concat(front, rest.slice(half));    // the web front stands in the middle of the server row
    order.forEach((id, i) => { pos[id] = [(i - (order.length - 1) / 2) * 3.3, 0.9, -12]; });
    const groups = {};                                                   // hosts behind another host (the web back ends)
    for (const id of NET.nodes.map(n => n.id).filter(id => !pos[id]).sort()) {
      const l = NET.links.find(x => x.includes(id) && pos[x[0] === id ? x[1] : x[0]]), up = l ? (l[0] === id ? l[1] : l[0]) : "";
      (groups[up] = groups[up] || []).push(id);
    }
    for (const [up, ids] of Object.entries(groups)) ids.forEach((id, i) => { const p = pos[up] || [0, 0.9, -12]; pos[id] = [p[0] + (i - (ids.length - 1) / 2) * 3.3, 0.6, p[2] - 3.6]; });
    return pos;
  }
  function shortName(id) {
    let m;
    if ((m = id.match(/^pc_(\d)/))) return "USER PC " + m[1];
    if ((m = id.match(/^switch_access_(\d)/))) return "ACCESS SWITCH " + m[1];
    if ((m = id.match(/^router_dist_(\d)/))) return "DISTRIBUTION " + m[1];
    if ((m = id.match(/^router_core_(\d)/))) return "CORE " + m[1];
    if (id === "server_access_router") return "SERVER GATEWAY";
    if (id === "dns_server") return "DNS";
    if (id === "dhcp_server") return "DHCP";
    if (id === "load_balancer") return "WEB FRONT";
    if ((m = id.match(/^web_server_(\d)/))) return "WEB " + m[1];
    if ((m = id.match(/^backend_web_(\d)/))) return "BACK END " + m[1];
    return id.toUpperCase();
  }

  // ----- small drawing helpers -----
  function glowTexture() {
    const c = document.createElement("canvas"); c.width = c.height = 128;
    const g = c.getContext("2d"), grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
    grad.addColorStop(0, "rgba(255,255,255,1)"); grad.addColorStop(0.25, "rgba(255,255,255,0.55)"); grad.addColorStop(0.6, "rgba(255,255,255,0.12)"); grad.addColorStop(1, "rgba(255,255,255,0)");
    g.fillStyle = grad; g.fillRect(0, 0, 128, 128);
    return new THREE.CanvasTexture(c);
  }
  function labelSprite(title, sub, scale) {
    const c = document.createElement("canvas"); c.width = 512; c.height = 128;
    const g = c.getContext("2d");
    g.font = "600 44px ui-monospace, Consolas, 'DejaVu Sans Mono', monospace"; g.textAlign = "center"; g.fillStyle = "rgba(200,244,255,0.97)"; g.fillText(title, 256, 52);
    g.font = "30px ui-monospace, Consolas, 'DejaVu Sans Mono', monospace"; g.fillStyle = "rgba(120,196,220,0.9)"; g.fillText(sub, 256, 98);
    const tex = new THREE.CanvasTexture(c); tex.anisotropy = 4;
    const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, depthWrite: false }));
    sp.scale.set(5.2 * (scale || 1), 1.3 * (scale || 1), 1);
    return sp;
  }
  function shape(role) {
    if (role === "pc") return new THREE.BoxGeometry(1.1, 0.8, 0.9);
    if (role === "switch") return new THREE.BoxGeometry(1.7, 0.4, 1.0);
    if (role === "dist") return new THREE.OctahedronGeometry(0.85);
    if (role === "core") return new THREE.IcosahedronGeometry(1.0);
    if (role === "server_router") return new THREE.OctahedronGeometry(1.05);
    if (role === "service") return new THREE.CylinderGeometry(0.6, 0.6, 1.1, 10);
    return new THREE.BoxGeometry(0.8, 0.9, 0.8);
  }
  const V = p => new THREE.Vector3(p[0], p[1], p[2]);
  const key = (a, b) => a < b ? a + "|" + b : b + "|" + a;
  const additive = (color, opacity, extra) => Object.assign({ color, transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false }, extra || {});

  // ----- the scene, built once -----
  function build() {
    try { renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true }); } catch (e) { renderer = null; return false; }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2)); renderer.setClearColor(0x000000, 0);
    stage.append(renderer.domElement);
    scene = new THREE.Scene(); scene.fog = new THREE.FogExp2(0x03101a, 0.012);
    camera = new THREE.PerspectiveCamera(42, 1, 0.1, 400); cam.target = new THREE.Vector3(0, 0.8, -1.2);
    glow = glowTexture();
    const pos = place();
    // the table: grid, rings and a slow sweep
    const grid = new THREE.GridHelper(80, 40, COL.floor, COL.floor); grid.material.transparent = true; grid.material.opacity = 0.55; grid.position.y = -0.4; scene.add(grid);
    for (const r of [6, 12, 18, 24]) {
      const ring = new THREE.Mesh(new THREE.RingGeometry(r - 0.04, r + 0.04, 96), new THREE.MeshBasicMaterial({ color: COL.dim, transparent: true, opacity: 0.5, side: THREE.DoubleSide }));
      ring.rotation.x = -Math.PI / 2; ring.position.set(0, -0.38, -1.5); scene.add(ring);
    }
    const sweep = new THREE.Mesh(new THREE.CircleGeometry(24, 48, 0, 0.5), new THREE.MeshBasicMaterial(additive(COL.line, 0.07, { side: THREE.DoubleSide })));
    sweep.rotation.x = -Math.PI / 2; sweep.position.set(0, -0.36, -1.5); scene.add(sweep);
    fx.push({ forever: true, tick: dt => { if (!still) sweep.rotation.z -= dt * 0.35; } });
    const dust = new THREE.BufferGeometry(), pts = [];
    for (let i = 0; i < 260; i++) { const a = i * 2.399963, r = 10 + (i * 37 % 50); pts.push(Math.cos(a) * r, 2 + (i * 53 % 30), Math.sin(a) * r - 2); }   // a fixed spiral: the same picture on every load
    dust.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
    scene.add(new THREE.Points(dust, new THREE.PointsMaterial({ color: COL.dim, size: 0.12, transparent: true, opacity: 0.8 })));
    // cables
    for (const [a, b] of NET.links) {
      const pa = V(pos[a]), pb = V(pos[b]), mat = new THREE.MeshBasicMaterial(additive(COL.line, 0.4));
      const m = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.035, pa.distanceTo(pb), 6, 1, true), mat);
      m.position.copy(pa).lerp(pb, 0.5); m.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), pb.clone().sub(pa).normalize()); scene.add(m);
      const halo = new THREE.Sprite(new THREE.SpriteMaterial(additive(COL.red, 0, { map: glow })));
      halo.position.copy(m.position); halo.scale.set(5.4, 5.4, 1); scene.add(halo);
      links.set(key(a, b), { a, b, mesh: m, mat, halo, heat: 0, truth: "" });
    }
    // hosts
    for (const n of NET.nodes) {
      const p = V(pos[n.id]), g = shape(n.role), group = new THREE.Group(); group.position.copy(p);
      const wire = new THREE.LineSegments(new THREE.EdgesGeometry(g), new THREE.LineBasicMaterial({ color: COL.node, transparent: true, opacity: 0.95 }));
      const body = new THREE.Mesh(g, new THREE.MeshBasicMaterial(additive(COL.line, 0.12)));
      const halo = new THREE.Sprite(new THREE.SpriteMaterial(additive(COL.line, 0.22, { map: glow }))); halo.scale.set(3.2, 3.2, 1);
      const stem = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, -0.4 - p.y, 0)]), new THREE.LineBasicMaterial({ color: COL.dim, transparent: true, opacity: 0.7 }));
      const foot = new THREE.Mesh(new THREE.RingGeometry(0.55, 0.62, 40), new THREE.MeshBasicMaterial({ color: COL.line, transparent: true, opacity: 0.55, side: THREE.DoubleSide }));
      foot.rotation.x = -Math.PI / 2; foot.position.y = -0.38 - p.y;
      const small = n.role === "web" || n.role === "service", label = labelSprite(shortName(n.id), n.id, small ? 0.86 : 1);
      label.position.set(0, n.role === "core" ? 1.9 : small ? 1.25 + 0.95 * (Math.round((pos[n.id][0] + 39.6) / 3.3) % 2) : 1.55, 0);   // neighbours in the server row carry their names at two heights
      group.add(body, wire, halo, stem, foot, label); scene.add(group);
      nodes.set(n.id, { id: n.id, role: n.role, p, wire, body, halo, foot, heat: 0, truth: "", user: "" });
      if (!still && (n.role === "core" || n.role === "dist" || n.role === "server_router")) fx.push({ forever: true, tick: dt => { wire.rotation.y += dt * 0.35; body.rotation.y += dt * 0.35; } });
    }
    fx.push({ forever: true, tick: (_dt, t) => paint(t) });
    // looking around: drag turns, wheel zooms
    const el = renderer.domElement;
    el.addEventListener("pointerdown", e => { cam.drag = { x: e.clientX, y: e.clientY }; cam.idle = 0; el.setPointerCapture(e.pointerId); });
    el.addEventListener("pointermove", e => { if (!cam.drag) return; cam.yaw -= (e.clientX - cam.drag.x) * 0.006; cam.pitch = Math.max(0.12, Math.min(1.35, cam.pitch + (e.clientY - cam.drag.y) * 0.005)); cam.drag = { x: e.clientX, y: e.clientY }; });
    el.addEventListener("pointerup", () => { cam.drag = null; cam.idle = 0; });
    el.addEventListener("wheel", e => { e.preventDefault(); cam.dist = Math.max(16, Math.min(70, cam.dist * (e.deltaY > 0 ? 1.08 : 0.93))); cam.idle = 0; }, { passive: false });
    window.addEventListener("resize", size);
    return true;
  }
  function size() {
    if (!renderer) return;
    const w = stage.clientWidth || 1, hgt = stage.clientHeight || 1;
    renderer.setSize(w, hgt, false); renderer.domElement.style.width = w + "px"; renderer.domElement.style.height = hgt + "px";
    camera.aspect = w / hgt; camera.fov = w / hgt < 1.2 ? 58 : 42; camera.updateProjectionMatrix();
  }

  // ----- steady colours: suspicion, the injected fault, the user's service -----
  function paint(t) {
    const beat = still ? 1 : 0.65 + 0.35 * Math.sin(t * 4.2);
    for (const n of nodes.values()) {
      let color = COL.line, op = 0.2, sc = 3.2, wire = COL.node;
      if (n.heat > 0.02) { color = COL.amber; op = 0.18 + 0.75 * n.heat; sc = 3.2 + 3.2 * n.heat; if (n.heat > 0.3) wire = COL.amber; }
      if (n.user === "down") { color = COL.red; op = 0.55 * beat + 0.2; sc = 4.4; wire = COL.red; }
      if (n.user === "up") { color = COL.green; op = 0.7; sc = 4.4; wire = COL.green; }
      if (n.truth === "fault" && reveal) { color = COL.red; op = 0.5 + 0.45 * beat; sc = 5.6; wire = COL.red; }
      if (n.truth === "fixed") { color = COL.green; op = 0.75; sc = 5.0; wire = COL.green; }
      n.halo.material.color.setHex(color); n.halo.material.opacity = op; n.halo.scale.set(sc, sc, 1);
      n.wire.material.color.setHex(wire); n.foot.material.color.setHex(wire === COL.node ? COL.line : wire);
    }
    for (const l of links.values()) {
      let color = COL.line, op = 0.4, halo = 0, haloColor = COL.red;
      if (l.heat > 0.02) { color = COL.amber; op = 0.45 + 0.5 * l.heat; }
      if (l.truth === "fault" && reveal) { color = COL.red; op = 1; halo = 0.55 + 0.45 * beat; }
      if (l.truth === "fixed") { color = COL.green; op = 1; halo = 0.6; haloColor = COL.green; }
      l.mat.color.setHex(color); l.mat.opacity = op; l.halo.material.opacity = halo; l.halo.material.color.setHex(haloColor);
    }
  }

  // ----- animations of one step -----
  function pulse(id, color, count, gap) {                                // rings that open around a host
    const n = nodes.get(id); if (!n) return;
    for (let i = 0; i < (count || 2); i++) {
      const ring = new THREE.Mesh(new THREE.RingGeometry(0.9, 1.0, 48), new THREE.MeshBasicMaterial(additive(color, 0, { side: THREE.DoubleSide })));
      ring.position.copy(n.p); scene.add(ring);
      fx.push({ t: -i * (gap || 0.35), life: 1.3,
        tick(dt) { this.t += dt; const k = Math.max(0, this.t / this.life); ring.lookAt(camera.position); ring.scale.setScalar(1 + 3.2 * k); ring.material.opacity = this.t < 0 ? 0 : 0.95 * (1 - k); return this.t < this.life; },
        end() { scene.remove(ring); ring.geometry.dispose(); ring.material.dispose(); } });
    }
  }
  function flashLink(a, b, color) {                                      // a burst in the middle of a cable
    const l = links.get(key(a, b)); if (!l) return;
    const sp = new THREE.Sprite(new THREE.SpriteMaterial(additive(color, 0, { map: glow })));
    sp.position.copy(l.mesh.position); scene.add(sp);
    fx.push({ t: 0, life: 1.5, tick(dt) { this.t += dt; const k = this.t / this.life; sp.scale.setScalar(2 + 5 * k); sp.material.opacity = 0.9 * (1 - k); return k < 1; }, end() { scene.remove(sp); sp.material.dispose(); } });
  }
  function packets(path, color, back, count) {                           // dots that travel along cables, there and (when asked) back
    const stops = (path || []).map(id => nodes.get(id)).filter(Boolean).map(n => n.p);
    if (stops.length < 2) return;
    const route = back ? stops.concat(stops.slice(0, -1).reverse()) : stops, legs = route.length - 1;
    for (let i = 0; i < (count || 4); i++) {
      const dot = new THREE.Sprite(new THREE.SpriteMaterial(additive(color, 0, { map: glow })));
      dot.scale.set(1.5, 1.5, 1); scene.add(dot);
      fx.push({ t: -i * 0.16, life: 1.5,
        tick(dt) { this.t += dt; if (this.t < 0) return true; const k = Math.min(0.9999, this.t / this.life) * legs, j = Math.floor(k); dot.position.copy(route[j]).lerp(route[j + 1], k - j); dot.material.opacity = 1; return this.t < this.life; },
        end() { scene.remove(dot); dot.material.dispose(); } });
    }
  }
  function siteOf(run, fault) {                                          // where a cause sits: the injected place when it is the true cause, else every place it could be
    const inst = D.instances[run.instance], truth = NET.truth[run.instance];
    if (fault === inst.fault && truth && (truth.nodes.length || truth.links.length)) return truth;
    return (NET.sites[inst.ticket_pc] || [])[F.indexOf(fault)] || { nodes: [], links: [] };
  }
  function play(run, k) {                                                // the moving part of step k
    if (!ok || still) return;
    const st = run.steps[k], kind = KIND[st[0]], pc = D.instances[run.instance].ticket_pc;
    if (kind === "ticket") pulse(pc, COL.red, 3);
    if (kind === "test") {
      const tool = NET.tools[st[1]]; if (!tool) return;
      for (const id of (tool.hosts[pc] || [])) pulse(id, COL.white, 2);
      if (tool.path && NET.paths[pc]) packets(NET.paths[pc][tool.path], st[2] === "ok" ? COL.white : COL.amber, true, 4);
    }
    if (kind === "repair" || kind === "rollback") {
      const site = siteOf(run, st[1].replace(/^repair_/, "")), c = kind === "repair" ? COL.green : COL.amber;
      for (const id of site.nodes) pulse(id, c, 3, 0.22);
      for (const [a, b] of site.links) flashLink(a, b, c);
    }
    if (kind === "verify" && NET.paths[pc]) packets(NET.paths[pc].web, st[2] === "pass" ? COL.green : COL.red, true, 6);
    if (kind === "escalate") for (const n of nodes.values()) if (n.role === "core") pulse(n.id, COL.amber, 2);
  }

  // ----- what is true after step k -----
  function stateAt(run, k) {
    const inst = D.instances[run.instance], steps = run.steps.slice(0, k + 1);
    const fixed = steps.some(st => KIND[st[0]] === "verify" && st[2] === "pass"), escalated = steps.some(st => KIND[st[0]] === "escalate");
    return { inst, fixed, escalated, belief: beliefAt(run, k) };
  }
  function apply(run, k) {
    const s0 = stateAt(run, k), pc = s0.inst.ticket_pc, sites = NET.sites[pc] || [], truth = NET.truth[run.instance] || { nodes: [], links: [] };
    for (const n of nodes.values()) { n.heat = 0; n.truth = ""; n.user = ""; }
    for (const l of links.values()) { l.heat = 0; l.truth = ""; }
    s0.belief.forEach((share, i) => {                                    // a host or cable glows with the belief of the causes that could sit there
      const site = sites[i]; if (!site) return;
      for (const id of site.nodes) if (nodes.has(id)) nodes.get(id).heat = Math.min(1, nodes.get(id).heat + share);
      for (const [a, b] of site.links) if (links.has(key(a, b))) links.get(key(a, b)).heat = Math.min(1, links.get(key(a, b)).heat + share);
    });
    for (const id of truth.nodes) if (nodes.has(id)) nodes.get(id).truth = s0.fixed ? "fixed" : "fault";
    for (const [a, b] of truth.links) if (links.has(key(a, b))) links.get(key(a, b)).truth = s0.fixed ? "fixed" : "fault";
    if (nodes.has(pc)) nodes.get(pc).user = s0.fixed ? "up" : "down";
    return s0;
  }

  // ----- the panels over the map -----
  const $ = id => document.getElementById(id);
  function stepLine(st) {
    const kind = KIND[st[0]];
    if (kind === "ticket") return ["TICKET", "user reports: " + words(st[2]), "red"];
    if (kind === "test") return ["TEST", st[1] + " → " + words(st[2]), st[2] === "ok" ? "" : "amber"];
    if (kind === "repair") return ["REPAIR", words(st[1]), "green"];
    if (kind === "verify") return ["CHECK", st[2] === "pass" ? "the user's service is back" : "the service still fails", st[2] === "pass" ? "green" : "red"];
    if (kind === "rollback") return ["CLEAN-UP", "estimated charge, nothing executed", "amber"];
    return ["ESCALATE", "handed to a human", "amber"];
  }
  function hud(x, k, s0) {
    const run = x.run, st = run.steps[k], inst = s0.inst, b = s0.belief, lead = leaders(b), thr = thresholdFor(run.tau, lead[0]), cost = costsAt(x, k);
    const [tag, text, tone] = stepLine(st);
    $("ops-now").replaceChildren(h("span", { class: "tag " + tone, text: tag }), h("span", { text: text }));
    const status = s0.fixed ? ["SERVICE RESTORED", "green"] : s0.escalated ? ["ESCALATED TO A HUMAN", "amber"] : KIND[st[0]] === "repair" ? ["REPAIRING", "green"] : ["DIAGNOSING", ""];
    $("ops-status").className = "ops-status " + status[1]; $("ops-status").textContent = status[0];
    $("ops-ticket").replaceChildren(
      h("div", { class: "k", text: "TICKET" }), h("div", { class: "v", text: inst.ticket_pc + " reports: " + words(inst.ticket_label || run.steps[0][2]) }),
      h("div", { class: "k", text: "AGENT" }), h("div", { class: "v", text: armLabel(x.arm) }),
      h("div", { class: "k", text: "REPAIRS AT" }), h("div", { class: "v", text: thr === null || thr === undefined ? "threshold " + tauText(run.tau) : "belief ≥ " + pct(thr) + (run.tau === "schedule" ? " (cost-dependent)" : "") }),
      h("div", { class: "k", text: "USERS HIT" }), h("div", { class: "v", text: String(x.row.n_users) }));
    $("ops-belief").replaceChildren(...F.map((f, i) => h("div", { class: "row" + (lead.includes(i) && lead.length < F.length ? " lead" : "") + (reveal && f === inst.fault ? " true" : "") },
      h("span", { class: "name", text: words(f) }),
      h("span", { class: "bar" }, h("i", { style: "width:" + (100 * b[i]).toFixed(1) + "%" }), thr !== null && thr !== undefined ? h("b", { style: "left:" + (100 * thr).toFixed(1) + "%" }) : null),
      h("span", { class: "num", text: pct(b[i]) }))));
    $("ops-log").replaceChildren(...run.steps.slice(0, k + 1).map((s1, i) => { const [t1, x1, c1] = stepLine(s1); return h("li", { class: (i === k ? "now " : "") + c1 },
      h("span", { class: "n", text: String(i + 1).padStart(2, "0") }), h("span", { class: "t", text: t1 }), h("span", { class: "x", text: x1 }), h("span", { class: "c", text: s1[5] ? sec(s1[5]) : "" })); }));
    $("ops-log").scrollTop = $("ops-log").scrollHeight;
    const upto = run.steps.slice(0, k + 1), count = kind => upto.filter(s1 => KIND[s1[0]] === kind).length;
    $("ops-clock").textContent = count("test") + " / " + count("repair"); $("ops-cost").textContent = sec(cost.total); $("ops-costnote").textContent = cost.end ? "FINAL COST (RECORDED)" : "COST SO FAR";
    $("ops-step").textContent = "STEP " + String(k + 1).padStart(2, "0") + " / " + String(run.steps.length).padStart(2, "0");
    $("ops-play").textContent = S.playing ? "PAUSE" : "PLAY"; $("ops-back").disabled = $("ops-first").disabled = k === 0; $("ops-next").disabled = k >= lastPos();
    $("ops-truth").textContent = reveal ? "INJECTED FAULT (hidden from the agent): " + words(inst.fault) + (inst.host ? " at " + inst.host + (inst.intf ? " " + inst.intf : "") : "") : "INJECTED FAULT: not shown";
  }
  function choices() {
    const c = normalise(), box = $("ops-choices");
    const sel = (label, value, options, on) => h("label", {}, h("span", { text: label }), h("select", { onchange: e => { on(e.target.value); S.pos = 0; refresh(); } }, options.map(([v, t]) => h("option", { value: v, selected: String(v) === String(value), text: t }))));
    box.replaceChildren(
      sel("FAULT", S.fault, c.faults.map(f => [f, words(f)]), v => { S.fault = v; S.seed = null; }),
      sel("INSTANCE", S.inst, D.instances.map((x, i) => [i, x]).filter(([, x]) => x.fault === S.fault).map(([i]) => [i, instLabel(i)]), v => { S.inst = Number(v); S.seed = null; }),
      sel("AGENT", S.arm, c.arms.map(a => [a, armLabel(a)]), v => { S.arm = v; }),
      sel("THRESHOLD", S.tau, c.taus.map(t => [t, tauText(t)]), v => { S.tau = v; }));
  }

  // ----- called by the page after every change of step or choice -----
  function sync() {
    if (!visible) return;
    choices();
    const x = S.shown[0];
    if (!x) { $("ops-now").textContent = "No trace is embedded for this choice."; return; }
    const k = Math.min(S.pos, x.run.steps.length - 1), s0 = ok ? apply(x.run, k) : stateAt(x.run, k), now = x.run.id + "|" + k;
    hud(x, k, s0);
    if (now !== shownKey) { shownKey = now; play(x.run, k); }
  }
  function frame(ms) {
    raf = visible ? requestAnimationFrame(frame) : 0;
    const t = ms / 1000, dt = Math.min(0.05, lastT ? t - lastT : 0.016); lastT = t;
    cam.idle += dt;
    if (!still && !cam.drag && cam.idle > 2.5) cam.sway += dt * 0.16;      // left alone, the view sways a little around where it was left
    const cp = Math.cos(cam.pitch), yaw = cam.yaw + 0.14 * Math.sin(cam.sway);
    camera.position.set(cam.target.x + cam.dist * cp * Math.sin(yaw), cam.target.y + cam.dist * Math.sin(cam.pitch), cam.target.z + cam.dist * cp * Math.cos(yaw));
    camera.lookAt(cam.target);
    for (let i = fx.length - 1; i >= 0; i--) { const f = fx[i]; if (f.tick(dt, t) === false && !f.forever) { if (f.end) f.end(); fx.splice(i, 1); } }
    renderer.render(scene, camera);
  }
  function setVisible(on) {
    visible = on; document.documentElement.classList.toggle("ops-on", on);
    if (!on) { if (raf) cancelAnimationFrame(raf); raf = 0; return; }
    if (!renderer && !root.classList.contains("flat")) { ok = typeof THREE !== "undefined" && build(); if (!ok) root.classList.add("flat"); }
    if (ok) { size(); lastT = 0; shownKey = ""; if (!raf) raf = requestAnimationFrame(frame); }
    sync();
  }
  function canDraw() {                                                   // asked before the view is made the opening one
    try { const c = document.createElement("canvas"); return typeof THREE !== "undefined" && !!(c.getContext("webgl2") || c.getContext("webgl")); } catch (e) { return false; }
  }
  $("ops-first").onclick = () => go(0); $("ops-back").onclick = () => go(S.pos - 1); $("ops-next").onclick = () => go(S.pos + 1); $("ops-play").onclick = () => toggle();
  $("ops-reveal").onclick = e => { reveal = !reveal; e.target.setAttribute("aria-pressed", String(reveal)); e.target.textContent = reveal ? "HIDE THE INJECTED FAULT" : "SHOW THE INJECTED FAULT"; sync(); };
  return { sync, setVisible, canDraw, look: (yaw, pitch, dist) => { cam.yaw = yaw; cam.pitch = pitch; cam.dist = dist; cam.idle = -1e9; }, state: () => ({ ok, visible, nodes: nodes.size, links: links.size, fx: fx.length }) };
})();
