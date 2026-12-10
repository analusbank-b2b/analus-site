"use strict";

(function () {
  // CORREÇÃO: A API_BASE agora usa o endereço do próprio site de forma dinâmica
  const API_BASE = window.location.origin;

  // 1. Injeta animações sutis de clique e transição sem alterar o tema base
  const style = document.createElement("style");
  style.textContent = `
    .analus-ripple-host { position: relative; overflow: hidden; }
    .analus-ripple {
      position: absolute;
      border-radius: 999px;
      background: rgba(139, 184, 212, 0.45);
      transform: translate(-50%, -50%) scale(0);
      animation: analusRipple 550ms cubic-bezier(.22,.7,.2,1) forwards;
      pointer-events: none;
    }
    @keyframes analusRipple {
      to { transform: translate(-50%, -50%) scale(3.6); opacity: 0; }
    }
    .analus-pop {
      animation: analusPop 320ms cubic-bezier(.22,.7,.2,1);
    }
    @keyframes analusPop {
      0% { opacity: 0.35; transform: translateY(8px) scale(0.99); }
      100% { opacity: 1; transform: translateY(0) scale(1); }
    }
    details[open] > *:not(summary) {
      animation: analusPop 260ms cubic-bezier(.22,.7,.2,1);
    }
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

    // Micro-animação de clique
    target.style.transition = "transform 160ms cubic-bezier(.22,.7,.2,1)";
    target.style.transform = "scale(0.97)";
    setTimeout(() => { target.style.transform = ""; }, 160);

    // Efeito ripple
    if (!target.classList.contains("analus-ripple-host")) {
      target.classList.add("analus-ripple-host");
    }
    const rect = target.getBoundingClientRect();
    const ripple = document.createElement("span");
    ripple.className = "analus-ripple";
    ripple.style.left = `${e.clientX - rect.left}px`;
    ripple.style.top = `${e.clientY - rect.top}px`;
    ripple.style.width = ripple.style.height = `${Math.max(rect.width, rect.height) * 0.6}px`;
    target.appendChild(ripple);
    setTimeout(() => ripple.remove(), 600);

    // Anima troca de abas ou painéis próximos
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

  // 2. Formulário de contratação / triagem -> /api/contracts
  const contractForm = document.getElementById("contractForm");
  if (contractForm) {
    contractForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const lgpd = document.getElementById("c-lgpd")?.checked;
      if (!lgpd) {
        return setMsg("contractMsg", "err", "Confirme o aceite da LGPD antes de enviar.");
      }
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
        setMsg("contractMsg", "info", "Registrando solicitação no servidor ANALUS...");
        const data = await postJson("/api/contracts", payload);
        setMsg("contractMsg", "ok", `Solicitação registrada! Protocolo: ${data.protocolo}.`);
      } catch (err) {
        setMsg("contractMsg", "err", `${err.message} (Verifique se o backend Python está rodando em ${API_BASE}).`);
      }
    });
  }

  // 3. Formulário de newsletter -> /api/newsletter
  const newsForm = document.getElementById("newsForm");
  if (newsForm) {
    newsForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const payload = {
        nome: document.getElementById("n-nome")?.value?.trim(),
        email: document.getElementById("n-email")?.value?.trim(),
      };
      try {
        setMsg("newsMsg", "info", "Enviando cadastro...");
        const data = await postJson("/api/newsletter", payload);
        setMsg("newsMsg", "ok", data.message || "Cadastro confirmado com sucesso.");
        newsForm.reset();
      } catch (err) {
        setMsg("newsMsg", "err", err.message);
      }
    });
  }

  // 4. Atendimento B2B -> /api/b2b
  window.requestB2B = async function () {
    const b2bSection = document.getElementById("treinamento-b2b");
    const inputs = b2bSection ? Array.from(b2bSection.querySelectorAll("input, select, textarea")) : [];
    const payload = {
      campos: inputs.map((el) => ({
        label: el.previousElementSibling?.textContent?.trim() || el.name || el.id || "campo",
        valor: el.value,
      })),
    };
    try {
      setMsg("b2bMsg", "info", "Registrando demanda B2B no servidor...");
      const data = await postJson("/api/b2b", payload);
      setMsg("b2bMsg", "ok", `Demanda B2B registrada! Protocolo: ${data.protocolo}.`);
    } catch (err) {
      setMsg("b2bMsg", "err", err.message);
    }
  };

  // 5. Checkout Pix + Verificação de Token + Portal do Aluno
  let pixPollTimer = null;
  let currentPixRef = null;

  async function renderPortalFromToken(token) {
    const res = await fetch(`${API_BASE}/api/portal/${encodeURIComponent(token)}`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Token inválido ou não liberado.");

    const portal = document.getElementById("portal");
    const title = document.getElementById("portalTitle");
    const meta = document.getElementById("portalMeta");
    const banner = document.getElementById("portalBanner");
    const content = document.getElementById("portalContent");

    if (portal) {
      portal.classList.remove("hidden");
      triggerPop(portal);
      portal.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    if (title) title.textContent = `Portal do Aluno — ${data.curso_titulo}`;
    if (meta) meta.textContent = `Licença ativa para ${data.aluno_nome} · Token: ${token}`;
    if (banner) {
      banner.className = "msg ok";
      banner.textContent = "Acesso validado no servidor. Materiais e aulas liberados abaixo.";
    }
    if (content) {
      const modulosHtml = (data.modulos || [])
        .map(
          (m) => `
          <div class="lesson">
            <h4>${m.titulo}</h4>
            <p>${m.resumo}</p>
            ${
              m.arquivo
                ? `<p><a href="${API_BASE}/materials/${encodeURIComponent(m.arquivo)}" target="_blank" rel="noopener">Abrir material (${m.arquivo}) →</a></p>`
                : `<p class="hint">Material pendente de envio no servidor.</p>`
            }
          </div>`
        )
        .join("");
      content.innerHTML = modulosHtml;
      triggerPop(content);
    }
  }

  window.verifyPayment = async function () {
    if (!currentPixRef) {
      return setMsg("verifyMsg", "err", "Gere uma cobrança Pix primeiro.");
    }
    try {
      setMsg("verifyMsg", "info", "Consultando status do pagamento no servidor...");
      const res = await fetch(`${API_BASE}/api/pix/status/${encodeURIComponent(currentPixRef)}`);
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Erro ao consultar pagamento.");

      if (data.status === "PAID" && data.token) {
        clearInterval(pixPollTimer);
        setMsg("verifyMsg", "ok", "Pagamento confirmado! Liberando portal...");
        await renderPortalFromToken(data.token);
      } else {
        // MENSAGEM ALTERADA AQUI CONFORME SUA SOLICITAÇÃO
        setMsg("verifyMsg", "info", "Após o pagamento efetuado, envie o comprovante à Analus para a liberação do curso. (Referência: " + currentPixRef + ")");
      }
    } catch (err) {
      // MENSAGEM DE ERRO TAMBÉM ALTERADA PARA FICAR MAIS AMIGÁVEL
      setMsg("verifyMsg", "info", "Após o pagamento efetuado, envie o comprovante à Analus para a liberação do curso. (Referência: " + currentPixRef + ")");
    }
  };

  // Intercepta submissão do checkoutForm se existir
  const checkoutForm = document.getElementById("checkoutForm");
  if (checkoutForm) {
    checkoutForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!document.getElementById("b-lgpd")?.checked) {
        return setMsg("checkoutMsg", "err", "Aceite os termos LGPD para gerar o Pix.");
      }
      const courseName = document.getElementById("checkoutCourseName")?.textContent?.trim() || "Curso ANALUS";
      const priceRaw = document.getElementById("checkoutCoursePrice")?.textContent || "97";
      const valor = Number(priceRaw.replace(/[^\d,]/g, "").replace(",", ".")) || 97.0;

      const payload = {
        nome: document.getElementById("b-nome")?.value?.trim(),
        email: document.getElementById("b-email")?.value?.trim(),
        whatsapp: document.getElementById("b-wa")?.value?.trim(),
        cpf: document.getElementById("b-cpf")?.value?.trim(),
        curso: courseName,
        valor,
      };

      try {
        setMsg("checkoutMsg", "info", "Gerando QR Code e referência Pix no backend...");
        const data = await postJson("/api/pix/create", payload);
        currentPixRef = data.ref;

        const pixArea = document.getElementById("pixArea");
        if (pixArea) {
          pixArea.classList.remove("hidden");
          triggerPop(pixArea);
        }
        if (document.getElementById("pixAmount")) {
          document.getElementById("pixAmount").textContent = `R$ ${valor.toFixed(2).replace(".", ",")}`;
        }
        if (document.getElementById("pixRef")) {
          document.getElementById("pixRef").textContent = data.ref;
        }
        if (document.getElementById("pixEmv")) {
          document.getElementById("pixEmv").textContent = data.emv;
        }
        const qrImg = document.querySelector("#pixQr img");
        if (qrImg && data.qr_data_url) {
          qrImg.src = data.qr_data_url;
        }

        setMsg("checkoutMsg", "ok", `Cobrança Pix criada (${data.ref}). Aguardando confirmação.`);

        clearInterval(pixPollTimer);
        pixPollTimer = setInterval(async () => {
          try {
            const stRes = await fetch(`${API_BASE}/api/pix/status/${encodeURIComponent(currentPixRef)}`);
            const stData = await stRes.json();
            if (stData.status === "PAID" && stData.token) {
              clearInterval(pixPollTimer);
              await renderPortalFromToken(stData.token);
            }
          } catch (_) {}
        }, 4000);
      } catch (err) {
        setMsg("checkoutMsg", "err", err.message);
      }
    });
  }

  // Rota de simulação forçada (apenas para testes locais)
  window.forcePaymentAndOpenPortal = async function() {
    if (!currentPixRef) {
      return setMsg("verifyMsg", "err", "Gere uma cobrança Pix primeiro.");
    }
    try {
      setMsg("verifyMsg", "info", "Simulando aprovação no backend...");
      
      // Chama a rota que força o pagamento no Python
      const res = await fetch(`${API_BASE}/api/pix/confirm/${encodeURIComponent(currentPixRef)}`, {
        method: 'POST' // Importante: enviamos via POST, como o Python espera
      });
      const data = await res.json();
      
      if (res.ok && data.status === "PAID") {
        setMsg("verifyMsg", "ok", "Pagamento aprovado na simulação! Abrindo portal...");
        await renderPortalFromToken(data.token);
      } else {
        throw new Error(data.detail || "Erro ao simular pagamento.");
      }
    } catch (err) {
      setMsg("verifyMsg", "err", err.message);
    }
  };

  // 6. Inventário real de materiais da pasta ./materials/
  async function loadMaterialsInventory() {
    const container = document.getElementById("materials");
    if (!container) return;
    try {
      const res = await fetch(`${API_BASE}/api/materials`);
      if (!res.ok) return;
      const data = await res.json();
      if (Array.isArray(data.items) && data.items.length > 0) {
        container.innerHTML = data.items
          .map((item) => {
            const statusTag = item.available
              ? `<a href="${API_BASE}/materials/${encodeURIComponent(item.filename)}" target="_blank" rel="noopener">${item.title} (${item.filename})</a>`
              : `<span>${item.title} — <em>pendente de upload (${item.filename})</em></span>`;
            return `<div>${statusTag}</div>`;
          })
          .join("");
      }
    } catch (_) {}
  }

  loadMaterialsInventory();
})();

