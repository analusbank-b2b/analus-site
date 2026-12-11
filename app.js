"use strict";

(function () {
  const API_BASE = window.location.origin;

  // ==========================================
  // 1. Variáveis de Controle do Checkout
  // ==========================================
  let cursoSelecionado = "Comunicação que Fecha";
  let valorSelecionado = 97.00;

  // ==========================================
  // 2. Estilos e Animações (Ripple e Pop)
  // ==========================================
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

  // ==========================================
  // 3. Funções do Modal de Checkout
  // ==========================================
  window.abrirModalCheckout = function(elemento) {
    // Tenta extrair os dados do botão clicado
    if (elemento && elemento.getAttribute) {
      const courseAttr = elemento.getAttribute('data-course');
      const priceAttr = elemento.getAttribute('data-price');
      
      if (courseAttr) cursoSelecionado = courseAttr;
      if (priceAttr) valorSelecionado = parseFloat(priceAttr);
    }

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

  // ==========================================
  // 4. Envio do Formulário de Checkout
  // ==========================================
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
        curso: cursoSelecionado, 
        valor: valorSelecionado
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

  // ==========================================
  // 5. Formulário de Contratação (Coordenação)
  // ==========================================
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

  // ==========================================
  // 6. Newsletter
  // ==========================================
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

  // ==========================================
  // 7. B2B
  // ==========================================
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

  // ==========================================
  // 8. Portal do Aluno
  // ==========================================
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

})();

