"use strict";

(function () {
  // Força o JavaScript a usar o mesmo endereço onde o site está hospedado
  const API_BASE = window.location.origin;
  
  // O SEU LINK DA STRIPE AQUI
  const STRIPE_PAYMENT_LINK = "https://buy.stripe.com/7sY14f1Q80Jx8EP3in87K01";

  // 1. Injeta animações sutis de clique e transição
  const style = document.createElement("style");
  style.textContent = `
    .analus-ripple-host { position: relative; overflow: hidden; }
    .analus-ripple {
      position: absolute; border-radius: 999px; background: rgba(139, 184, 212, 0.45);
      transform: translate(-50%, -50%) scale(0); animation: analusRipple 550ms cubic-bezier(.22,.7,.2,1) forwards;
      pointer-events: none;
    }
    @keyframes analusRipple { to { transform: translate(-50%, -50%) scale(3.6); opacity: 0; } }
    .analus-pop { animation: analusPop 320ms cubic-bezier(.22,.7,.2,1); }
    @keyframes analusPop { 0% { opacity: 0.35; transform: translateY(8px) scale(0.99); } 100% { opacity: 1; transform: translateY(0) scale(1); } }
    details[open] > *:not(summary) { animation: analusPop 260ms cubic-bezier(.22,.7,.2,1); }
  `;
  document.head.appendChild(style);

  function triggerPop(el) {
    if (!el) return;
    el.classList.remove("analus-pop");
    void el.offsetWidth;
    el.classList.add("analus-pop");
  }

  document.addEventListener("click", (e) => {
    const target = e.target.closest("button, .btn, .tab-btn, summary");
    if (!target) return;
    
    target.style.transition = "transform 160ms cubic-bezier(.22,.7,.2,1)";
    target.style.transform = "scale(0.97)";
    setTimeout(() => { target.style.transform = ""; }, 160);

    if (!target.classList.contains("analus-ripple-host")) target.classList.add("analus-ripple-host");
    
    const rect = target.getBoundingClientRect();
    const ripple = document.createElement("span");
    ripple.className = "analus-ripple";
    ripple.style.left = `${e.clientX - rect.left}px`;
    ripple.style.top = `${e.clientY - rect.top}px`;
    ripple.style.width = ripple.style.height = `${Math.max(rect.width, rect.height) * 0.6}px`;
    target.appendChild(ripple);
    setTimeout(() => ripple.remove(), 600);

    if (target.matches(".tab-btn")) {
      setTimeout(() => {
        triggerPop(document.getElementById("coordPanel"));
        triggerPop(document.getElementById("coursePanel"));
      }, 40);
    }
  });

  function setMsg(id, type, text) {
    const el = document.getElementById(id);
    if (!el) return;
    el.className = `msg ${type}`;
    el.textContent = text;
    triggerPop(el);
  }

  async function postJson(path, payload) {
    const res = await fetch(`${API_BASE}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || data.message || "Falha na comunicação com o servidor.");
    return data;
  }

  // 2. Formulário de contratação
  const contractForm = document.getElementById("contractForm");
  if (contractForm) {
    contractForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!document.getElementById("c-lgpd")?.checked) return setMsg("contractMsg", "err", "Confirme o aceite da LGPD.");
      const payload = {
        nome: document.getElementById("c-nome")?.value?.trim(),
        email: document.getElementById("c-email")?.value?.trim(),
        whatsapp: document.getElementById("c-wa")?.value?.trim(),
        tipo: document.getElementById("c-tipo")?.value,
        nivel: document.getElementById("c-nivel")?.value,
        urgencia: document.getElementById("c-urgencia")?.value,
        descricao: document.getElementById("c-desc")?.value?.trim(),
      };
      try {
        setMsg("contractMsg", "info", "Registrando solicitação...");
        const data = await postJson("/api/contracts", payload);
        setMsg("contractMsg", "ok", `Solicitação registrada! Protocolo: ${data.protocolo}.`);
      } catch (err) {
        setMsg("contractMsg", "err", err.message);
      }
    });
  }

  // 3. Newsletter
  const newsForm = document.getElementById("newsForm");
  if (newsForm) {
    newsForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const payload = {
        nome: document.getElementById("n-nome")?.value?.trim(),
        email: document.getElementById("n-email")?.value?.trim(),
      };
      try {
        setMsg("newsMsg", "info", "Enviando...");
        const data = await postJson("/api/newsletter", payload);
        setMsg("newsMsg", "ok", data.message || "Cadastro confirmado.");
        newsForm.reset();
      } catch (err) {
        setMsg("newsMsg", "err", err.message);
      }
    });
  }

  // 4. B2B
  window.requestB2B = async function () {
    const b2bSection = document.getElementById("treinamento-b2b");
    const inputs = b2bSection ? Array.from(b2bSection.querySelectorAll("input, select, textarea")) : [];
    const payload = { campos: inputs.map((el) => ({ label: el.previousElementSibling?.textContent?.trim() || el.name || "campo", valor: el.value })) };
    try {
      setMsg("b2bMsg", "info", "Registrando demanda...");
      const data = await postJson("/api/b2b", payload);
      setMsg("b2bMsg", "ok", `Demanda registrada! Protocolo: ${data.protocolo}.`);
    } catch (err) {
      setMsg("b2bMsg", "err", err.message);
    }
  };

  // 5. Portal do Aluno (para quem já comprou)
  let currentPixRef = null; // Mantido para compatibilidade

  async function renderPortalFromToken(token) {
    const res = await fetch(`${API_BASE}/api/portal/${encodeURIComponent(token)}`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Token inválido.");

    const portal = document.getElementById("portal");
    const title = document.getElementById("portalTitle");
    const meta = document.getElementById("portalMeta");
    const banner = document.getElementById("portalBanner");
    const content = document.getElementById("portalContent");

    if (portal) { portal.classList.remove("hidden"); triggerPop(portal); portal.scrollIntoView({ behavior: "smooth", block: "start" }); }
    if (title) title.textContent = `Portal do Aluno — ${data.curso_titulo}`;
    if (meta) meta.textContent = `Licença ativa para ${data.aluno_nome} · Token: ${token}`;
    if (banner) { banner.className = "msg ok"; banner.textContent = "Acesso validado no servidor. Materiais e aulas liberados abaixo."; }
    if (content) {
      content.innerHTML = (data.modulos || []).map(m => `
          <div class="lesson">
            <h4>${m.titulo}</h4>
            <p>${m.resumo}</p>
            ${m.arquivo ? `<p><a href="${API_BASE}/materials/${encodeURIComponent(m.arquivo)}" target="_blank" rel="noopener">Abrir material (${m.arquivo}) →</a></p>` : `<p class="hint">Material pendente.</p>`}
          </div>
        `).join("");
      triggerPop(content);
    }
  }

  // 6. O BOTÃO DE COMPRA AGORA REDIRECIONA PARA A STRIPE
  const checkoutForm = document.getElementById("checkoutForm");
  if (checkoutForm) {
    checkoutForm.addEventListener("submit", (e) => {
      e.preventDefault();
      
      // Exige o aceite da LGPD
      if (!document.getElementById("b-lgpd")?.checked) {
        return setMsg("checkoutMsg", "err", "Aceite os termos LGPD para continuar.");
      }

      // Redireciona o cliente para o link de pagamento da Stripe
      setMsg("checkoutMsg", "info", "Redirecionando para o ambiente de pagamento seguro...");
      
      // Um pequeno delay para o usuário ver a mensagem antes de sair da página
      setTimeout(() => {
        window.location.href = STRIPE_PAYMENT_LINK;
      }, 800);
    });
  }

  // 7. Função de verificação (Caso alguém tente usar a página antiga)
  window.verifyPayment = async function () {
    setMsg("verifyMsg", "info", "As compras agora são processadas via Stripe. Verifique seu e-mail para receber o acesso.");
  };

  // 8. Inventário de materiais
  async function loadMaterialsInventory() {
    const container = document.getElementById("materials");
    if (!container) return;
    try {
      const res = await fetch(`${API_BASE}/api/materials`);
      if (!res.ok) return;
      const data = await res.json();
      if (Array.isArray(data.items) && data.items.length > 0) {
        container.innerHTML = data.items.map(item => `
          <div>${item.available 
            ? `<a href="${API_BASE}/materials/${encodeURIComponent(item.filename)}" target="_blank" rel="noopener">${item.title} (${item.filename})</a>`
            : `<span>${item.title} — <em>pendente de upload</em></span>`}
          </div>
        `).join("");
      }
    } catch (_) {}
  }
  loadMaterialsInventory();

})();

