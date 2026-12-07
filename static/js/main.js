/**
 * Common frontend behaviors: mobile nav, password visibility toggle,
 * strict 10-digit numeric phone input enforcement, dismissible flash alerts,
 * and client-side form validation.
 */
document.addEventListener("DOMContentLoaded", () => {
  // Mobile navbar toggle on public pages
  const navToggle = document.getElementById("navToggle");
  const navLinks = document.getElementById("navLinks");
  if (navToggle && navLinks) {
    navToggle.addEventListener("click", () => {
      navLinks.classList.toggle("open");
    });
  }

  // Show/hide password toggle buttons
  document.querySelectorAll(".toggle-password").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-target");
      const input = document.getElementById(targetId);
      if (!input) return;
      const isHidden = input.type === "password";
      input.type = isHidden ? "text" : "password";
      btn.textContent = isHidden ? "Hide" : "Show";
    });
  });

  // Strict 10-digit numeric phone validation (digits 0-9 only, max 10 digits)
  const phoneInputs = document.querySelectorAll("input[name='phone'], input[data-phone-10]");
  const getOrCreatePhoneError = (input) => {
    let errEl = input.parentElement.querySelector(".phone-error-msg");
    if (!errEl) {
      errEl = document.createElement("div");
      errEl.className = "phone-error-msg";
      errEl.style.color = "#b91c1c";
      errEl.style.fontSize = "0.8rem";
      errEl.style.fontWeight = "600";
      errEl.style.marginTop = "0.28rem";
      errEl.style.display = "none";
      input.insertAdjacentElement("afterend", errEl);
    }
    return errEl;
  };

  phoneInputs.forEach((input) => {
    input.setAttribute("type", "tel");
    input.setAttribute("inputmode", "numeric");
    input.setAttribute("maxlength", "10");
    input.setAttribute("pattern", "[0-9]{10}");

    const errEl = getOrCreatePhoneError(input);

    const sanitizeDigits = () => {
      const raw = input.value;
      const digits = raw.replace(/[^0-9]/g, "").slice(0, 10);
      if (raw !== digits) {
        input.value = digits;
      }
      if (digits.length === 10) {
        input.setCustomValidity("");
        errEl.style.display = "none";
        errEl.textContent = "";
      }
    };

    input.addEventListener("keydown", (e) => {
      const allowedControlKeys = [
        "Backspace",
        "Delete",
        "Tab",
        "Escape",
        "Enter",
        "ArrowLeft",
        "ArrowRight",
        "ArrowUp",
        "ArrowDown",
        "Home",
        "End",
      ];
      if (allowedControlKeys.includes(e.key) || e.ctrlKey || e.metaKey) {
        return;
      }
      if (!/^[0-9]$/.test(e.key)) {
        e.preventDefault();
        errEl.textContent = "Only digits (0–9) are allowed for phone numbers.";
        errEl.style.display = "block";
        return;
      }
      const selectionLen = (input.selectionEnd || 0) - (input.selectionStart || 0);
      if (input.value.length >= 10 && selectionLen === 0) {
        e.preventDefault();
      }
    });

    input.addEventListener("paste", (e) => {
      e.preventDefault();
      const pasted = (e.clipboardData || window.clipboardData).getData("text") || "";
      const digitsOnly = pasted.replace(/[^0-9]/g, "");
      if (!digitsOnly && pasted.trim().length > 0) {
        errEl.textContent = "Only digits (0–9) are allowed; letters and symbols cannot be pasted.";
        errEl.style.display = "block";
        return;
      }
      const start = input.selectionStart || 0;
      const end = input.selectionEnd || 0;
      const combined = (
        input.value.slice(0, start) +
        digitsOnly +
        input.value.slice(end)
      )
        .replace(/[^0-9]/g, "")
        .slice(0, 10);
      input.value = combined;
      sanitizeDigits();
    });

    input.addEventListener("input", sanitizeDigits);

    const parentForm = input.closest("form");
    if (parentForm && !parentForm.hasAttribute("data-phone-validated")) {
      parentForm.setAttribute("data-phone-validated", "true");
      parentForm.addEventListener("submit", (e) => {
        let validAll = true;
        parentForm.querySelectorAll("input[name='phone'], input[data-phone-10]").forEach((pInput) => {
          const cleanVal = pInput.value.replace(/[^0-9]/g, "").slice(0, 10);
          pInput.value = cleanVal;
          const pErr = getOrCreatePhoneError(pInput);
          if (!/^[0-9]{10}$/.test(cleanVal)) {
            validAll = false;
            pInput.setCustomValidity("Please enter an exact 10-digit phone number (0–9 only).");
            pErr.textContent = "Please enter an exact 10-digit phone number (digits 0–9 only).";
            pErr.style.display = "block";
            pInput.focus();
          } else {
            pInput.setCustomValidity("");
            pErr.style.display = "none";
          }
        });
        if (!validAll) {
          e.preventDefault();
        }
      });
    }
  });

  // Flash alert close buttons & gentle auto-dismiss for non-error alerts
  document.querySelectorAll(".alert").forEach((alert) => {
    const closeBtn = alert.querySelector(".alert-close");
    if (closeBtn) {
      closeBtn.addEventListener("click", () => alert.remove());
    }
    if (alert.classList.contains("alert-success") || alert.classList.contains("alert-info")) {
      setTimeout(() => {
        if (alert.parentElement) alert.remove();
      }, 6000);
    }
  });

  // Confirm password match validation where applicable
  document.querySelectorAll("form[data-match-passwords]").forEach((form) => {
    form.addEventListener("submit", (e) => {
      const pwd = form.querySelector("[data-password-primary]");
      const confirm = form.querySelector("[data-password-confirm]");
      if (pwd && confirm && pwd.value !== confirm.value) {
        e.preventDefault();
        alert("Password and Confirm Password do not match.");
        confirm.focus();
      }
    });
  });

  // Prevent accidental double-submits and provide clear loading state on submit buttons
  document.querySelectorAll("form").forEach((form) => {
    form.addEventListener("submit", (e) => {
      if (e.defaultPrevented) return;
      const submitBtn = form.querySelector("button[type='submit']");
      if (submitBtn && !submitBtn.disabled) {
        submitBtn.dataset.originalText = submitBtn.textContent;
        submitBtn.disabled = true;
        submitBtn.style.opacity = "0.75";
        submitBtn.textContent = "Processing...";
        setTimeout(() => {
          if (submitBtn.disabled) {
            submitBtn.disabled = false;
            submitBtn.style.opacity = "";
            submitBtn.textContent = submitBtn.dataset.originalText || "Submit";
          }
        }, 8000);
      }
    });
  });
});
