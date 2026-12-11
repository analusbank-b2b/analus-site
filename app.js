"use strict";

(function () {
  // Força o JavaScript a usar o mesmo endereço onde o site está hospedado
  const API_BASE = window.location.origin;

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

  // 2. Funções do Modal de Checkout (WyzeCash)
  window.abrirModalCheckout = function() {
    const modal = document.getElementById('checkoutModal');
    if (modal) {
      modal.style.display = 'flex';
      document.getElementById('modalStepForm').style.display = 'block';
      document.getElementById('modalStepQrCode').style.display = 'none';
      document.getElementById('checkoutMsg').textContent = '';
    }
  };

  window.fecharModalCheckout = function() {
    const modal = document.getElementById('checkoutModal');
    if (modal) modal.style.display = 'none';
  };

  window.copiarPix = function() {
    const textarea = document.getElementById('txtCopiaECola');
    if (textarea) {
      textarea.select();
      document.execCommand('copy');
      alert('Código Pix copiado!');
    }
  };

  // 3. Lógica de envio do formulário do modal
  const wyzeForm = document.getElementById('wyzeCheckoutForm');
  if (wyzeForm) {
    wyzeForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      
      const btn = document.getElementById('btnPagar');
      const msg = document.getElementById('checkoutMsg');

      if (!document.getElementById('b-lgpd')?.checked) {
        msg.style.color = '#d9534f';
        msg.textContent = 'Você precisa aceitar os termos de LGPD.';
        return;
      }

      btn.textContent = 'Processando...';
      btn.disabled = true;
      msg.textContent = '';

      const payload = {
        nome: document.getElementById('b-nome').value.trim(),
        email: document.getElementById('b-email').value.trim(),
        whatsapp: document.getElementById('b-wa').value.trim(),
        cpf: document.getElementById('b-cpf').value.trim(),
        curso: "Comunicação que Fecha",
        valor: 97.00
      };

      try {
        const data = await postJson('/api/wyzecash/create', payload);

        if (data.qr_code) {
          document.getElementById('imgQrCode').src = data.qr_code;
          document.getElementById('txtCopiaECola').value = data.copy_paste || '';
          document.getElementById('modalStepForm').style.display = 'none';
          document.getElementById('modalStepQrCode').style.display = 'block';
        } else if (data.checkout_url) {
          window.location.href = data.checkout_url;
        } else {
          throw new Error('QR Code não retornado pelo servidor.');
        }
      } catch (err) {
        msg.style.color = '#d9534f';
        msg.textContent = err.message;
        btn.textContent = 'Gerar Pagamento Seguro (Pix)';
        btn.disabled = false;
      }
    });
  }

  // 4. Formulário de contratação (Coordenação)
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

  // 5. Newsletter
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

  // 6. B2B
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

  // 7. Portal do Aluno
  window.liberarAcesso = async function () {
    const digits = document.getElementById('portalDigits').value.trim();
    const msg = document.getElementById('portalMsg');
    
    if (digits.length !== 4) {
      msg.style.color = '#d9534f';
      msg.textContent = 'Digite os 4 últimos números do celular.';
      return;
    }

    msg.style.color = '#8bb8d4';
    msg.textContent = 'Verificando...';

    try {
      const data = await postJson('/api/portal/access', { last_digits: digits });
      
      document.getElementById('login4Digits').style.display = 'none';
      document.getElementById('portalContent').style.display = 'block';
      
    } catch (err) {
      msg.style.color = '#d9534f';
      msg.textContent = err.message;
    }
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
