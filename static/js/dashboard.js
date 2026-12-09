/**
 * Dashboard interactivity: mobile sidebar toggle, notification bell dropdown,
 * dynamic vehicle-compatible service & mechanic matching, table filtering,
 * modal dialogs, live bill calculator, and Print/PDF invoice trigger.
 */
document.addEventListener("DOMContentLoaded", () => {
  // Mobile sidebar toggle
  const sidebar = document.getElementById("dashboardSidebar");
  const sidebarToggle = document.getElementById("sidebarToggle");
  if (sidebar && sidebarToggle) {
    sidebarToggle.addEventListener("click", () => {
      sidebar.classList.toggle("open");
    });
    document.addEventListener("click", (event) => {
      if (
        window.innerWidth <= 960 &&
        sidebar.classList.contains("open") &&
        !sidebar.contains(event.target) &&
        !sidebarToggle.contains(event.target)
      ) {
        sidebar.classList.remove("open");
      }
    });
  }

  // Customer Notification Bell dropdown + automatic read on open
  const notifBellBtn = document.getElementById("notifBellBtn");
  const notifDropdown = document.getElementById("notifDropdown");
  if (notifBellBtn && notifDropdown) {
    let markInFlight = false;

    const syncUnreadUI = (remainingUnread) => {
      const count = Math.max(0, Number(remainingUnread) || 0);
      notifBellBtn.dataset.unreadCount = String(count);

      const topBadge = document.getElementById("notifUnreadBadge");
      const sidebarBadge = document.getElementById("sidebarNotifBadge");
      if (count === 0) {
        if (topBadge) topBadge.remove();
        if (sidebarBadge) sidebarBadge.remove();
      } else {
        if (topBadge) topBadge.textContent = String(count);
        if (sidebarBadge) sidebarBadge.textContent = String(count);
      }

      const headerText = document.getElementById("notifDropdownHeaderText");
      if (headerText) {
        headerText.textContent = `Notifications (${count} unread)`;
      }
    };

    const markUnreadOnOpen = async () => {
      const unreadCount = Number(notifBellBtn.dataset.unreadCount || "0");
      if (unreadCount <= 0 || markInFlight) {
        return;
      }
      const markUrl = notifBellBtn.dataset.markReadUrl;
      if (!markUrl) {
        return;
      }
      const csrfMeta = document.querySelector('meta[name="csrf-token"]');
      const csrfToken = csrfMeta ? csrfMeta.getAttribute("content") : "";
      const maxNotifId = Number(notifBellBtn.dataset.maxNotifId || "0");

      markInFlight = true;
      try {
        const response = await fetch(markUrl, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfToken,
          },
          body: JSON.stringify(maxNotifId > 0 ? { max_id: maxNotifId } : {}),
        });
        if (!response.ok) {
          return;
        }
        const data = await response.json();
        syncUnreadUI(data.unread_count);

        notifDropdown.querySelectorAll(".notif-item.unread").forEach((item) => {
          const itemId = Number(item.dataset.notifId || "0");
          if (!maxNotifId || itemId <= maxNotifId) {
            item.classList.remove("unread");
            const pill = item.querySelector(".notif-new-pill");
            if (pill) {
              pill.textContent = "Read";
              pill.style.color = "var(--text-muted)";
            }
          }
        });
      } catch (_err) {
        // Keep badge count intact if the request fails
      } finally {
        markInFlight = false;
      }
    };

    notifBellBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const isOpen = notifDropdown.classList.toggle("open");
      notifBellBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
      if (isOpen) {
        markUnreadOnOpen();
      }
    });
    document.addEventListener("click", (e) => {
      if (!notifDropdown.contains(e.target) && !notifBellBtn.contains(e.target)) {
        notifDropdown.classList.remove("open");
        notifBellBtn.setAttribute("aria-expanded", "false");
      }
    });
  }

  // Live table search
  document.querySelectorAll("[data-table-search]").forEach((input) => {
    const tableSelector = input.getAttribute("data-table-search");
    const table = document.querySelector(tableSelector);
    if (!table) return;

    input.addEventListener("input", () => {
      const term = input.value.trim().toLowerCase();
      table.querySelectorAll("tbody tr").forEach((row) => {
        const text = row.textContent.toLowerCase();
        row.style.display = text.includes(term) ? "" : "none";
      });
    });
  });

  // Generic modal open/close handlers
  document.querySelectorAll("[data-open-modal]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const modalId = btn.getAttribute("data-open-modal");
      const modal = document.getElementById(modalId);
      if (modal) modal.classList.add("open");
    });
  });

  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const modal = btn.closest(".modal-backdrop");
      if (modal) modal.classList.remove("open");
    });
  });

  document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) backdrop.classList.remove("open");
    });
  });

  // Live total preview on billing forms (service + labour + additional + tax)
  document.querySelectorAll("[data-bill-form]").forEach((form) => {
    const labourInput = form.querySelector("input[name='labour_charges']");
    const serviceInput = form.querySelector("input[name='service_charges']");
    const extraInput = form.querySelector("input[name='additional_charges']");
    const taxInput = form.querySelector("input[name='tax_rate']");
    const totalOut = form.querySelector("[data-bill-total]");
    if (!labourInput || !extraInput || !totalOut) return;

    const recalc = () => {
      const labour = Math.max(0, parseFloat(labourInput.value) || 0);
      const service = Math.max(0, parseFloat(serviceInput ? serviceInput.value : 0) || 0);
      const extra = Math.max(0, parseFloat(extraInput.value) || 0);
      const taxRate = Math.min(100, Math.max(0, parseFloat(taxInput ? taxInput.value : 0) || 0));
      const subtotal = labour + service + extra;
      const tax = (subtotal * taxRate) / 100;
      totalOut.textContent = (subtotal + tax).toFixed(2);
    };
    labourInput.addEventListener("input", recalc);
    if (serviceInput) serviceInput.addEventListener("input", recalc);
    extraInput.addEventListener("input", recalc);
    if (taxInput) taxInput.addEventListener("input", recalc);
    recalc();
  });

  // Confirm actions
  document.querySelectorAll("[data-confirm]").forEach((el) => {
    el.addEventListener("click", (e) => {
      const msg = el.getAttribute("data-confirm");
      if (msg && !window.confirm(msg)) {
        e.preventDefault();
      }
    });
  });

  // Print / Save as PDF bill button
  const printBtn = document.getElementById("printBillBtn");
  if (printBtn) {
    printBtn.addEventListener("click", () => window.print());
  }

  // Vehicle Registration: Filter subcategories by selected vehicle type & auto-adjust fuel for EV
  document.querySelectorAll("[data-vehicle-form]").forEach((form) => {
    const typeSelect = form.querySelector("[data-vehicle-type-select]");
    const catSelect = form.querySelector("[data-category-select]");
    const fuelSelect = form.querySelector("[data-fuel-select]");
    if (!typeSelect || !catSelect) return;

    const syncCategories = () => {
      const selectedType = typeSelect.value;
      let firstVisible = null;
      Array.from(catSelect.options).forEach((opt) => {
        if (!opt.value) return;
        const optType = opt.getAttribute("data-vtype");
        const matches = !selectedType || optType === selectedType;
        opt.hidden = !matches;
        opt.disabled = !matches;
        if (matches && !firstVisible) firstVisible = opt;
      });
      if (catSelect.selectedOptions.length && catSelect.selectedOptions[0].disabled) {
        catSelect.value = firstVisible ? firstVisible.value : "";
      } else if (!catSelect.value && firstVisible) {
        catSelect.value = firstVisible.value;
      }
      if (fuelSelect && selectedType === "Electric Vehicle (EV)") {
        fuelSelect.value = "Electric";
      }
    };

    typeSelect.addEventListener("change", syncCategories);
    syncCategories();
  });

  // Customer Book Service: Dynamic compatible services & skill-matched mechanics loader
  const bookVehicleSelect = document.getElementById("bookVehicle");
  const servicesContainer = document.getElementById("compatibleServicesContainer");
  const mechanicsContainer = document.getElementById("matchedMechanicsContainer");
  const vehicleCategoryInfo = document.getElementById("vehicleCategoryInfo");

  if (bookVehicleSelect && servicesContainer && mechanicsContainer) {
    const escapeHtml = (str) =>
      String(str || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");

    const renderMechanics = (mechanics) => {
      if (!mechanics || mechanics.length === 0) {
        mechanicsContainer.innerHTML =
          '<div class="alert alert-warning" style="margin:0;"><span>No qualified mechanic with matching experience is currently available for this vehicle category and selected service(s). You may still submit the booking for Admin review.</span></div>';
        return;
      }

      const cardsHtml = mechanics
        .map((m) => {
          const ratingTxt =
            m.rating_count > 0
              ? `${m.avg_rating}/5 (${m.rating_count} review${m.rating_count > 1 ? "s" : ""})`
              : "New (No ratings yet)";
          const initials = (m.full_name || "M")
            .split(" ")
            .map((p) => p[0])
            .join("")
            .slice(0, 2)
            .toUpperCase();
          const avatarHtml = m.profile_photo
            ? `<img src="/static/${escapeHtml(m.profile_photo)}" alt="${escapeHtml(m.full_name)}" class="mech-avatar">`
            : `<div class="mech-avatar">${escapeHtml(initials)}</div>`;

          return `
            <label class="mech-match-card" style="cursor:pointer;">
              <div style="display:flex; align-items:center; gap:0.6rem;">
                <input type="radio" name="preferred_mechanic_id" value="${m.id}">
                ${avatarHtml}
                <div>
                  <strong style="color:var(--navy-900);">${escapeHtml(m.full_name)}</strong>
                  <div style="font-size:0.78rem; color:var(--text-muted);">
                    ${m.experience_years} yrs exp &bull; ${escapeHtml(m.availability_status)}
                  </div>
                </div>
              </div>
              <div style="font-size:0.8rem;">
                <span class="star-rating">&#9733; ${escapeHtml(ratingTxt)}</span> &bull;
                <strong>${m.completed_jobs}</strong> jobs completed
              </div>
              <div style="font-size:0.78rem; color:var(--text-muted);">
                <strong>Skills:</strong> ${escapeHtml(m.skills || m.specialization)}
              </div>
            </label>
          `;
        })
        .join("");

      mechanicsContainer.innerHTML = `<div class="mech-match-grid">${cardsHtml}</div>`;
    };

    const refreshMechanicsOnly = async (vehicleId) => {
      const checkedIds = Array.from(
        servicesContainer.querySelectorAll("input[name='service_ids']:checked")
      ).map((cb) => cb.value);
      const dateInput = document.getElementById("bookDate");
      const params = new URLSearchParams();
      if (checkedIds.length) params.set("service_ids", checkedIds.join(","));
      if (dateInput && dateInput.value) params.set("preferred_date", dateInput.value);
      const query = params.toString() ? `?${params.toString()}` : "";
      try {
        const res = await fetch(`/customer/api/vehicle-services/${vehicleId}${query}`);
        if (!res.ok) return;
        const data = await res.json();
        renderMechanics(data.mechanics);
      } catch (err) {
        console.error("Failed to load mechanics:", err);
      }
    };

    const loadVehicleCompatibility = async (vehicleId) => {
      if (!vehicleId) {
        servicesContainer.innerHTML =
          '<p style="color:var(--text-muted); font-size:0.9rem;">Select a vehicle above to load compatible services.</p>';
        mechanicsContainer.innerHTML = "";
        if (vehicleCategoryInfo) vehicleCategoryInfo.textContent = "";
        return;
      }

      try {
        const dateInput = document.getElementById("bookDate");
        const q = dateInput && dateInput.value ? `?preferred_date=${encodeURIComponent(dateInput.value)}` : "";
        const res = await fetch(`/customer/api/vehicle-services/${vehicleId}${q}`);
        if (!res.ok) return;
        const data = await res.json();

        if (vehicleCategoryInfo && data.vehicle) {
          vehicleCategoryInfo.innerHTML = `Detected Category: <strong>${escapeHtml(
            data.vehicle.category_display
          )}</strong> &bull; Fuel: <strong>${escapeHtml(data.vehicle.fuel_type)}</strong>`;
        }

        if (!data.services || data.services.length === 0) {
          servicesContainer.innerHTML =
            '<div class="alert alert-warning"><span>No active services configured for this vehicle category.</span></div>';
        } else {
          const items = data.services
            .map(
              (s) => `
              <label class="check-card">
                <input type="checkbox" name="service_ids" value="${s.id}">
                <div>
                  <strong>${escapeHtml(s.name)}</strong>
                  <div style="font-size:0.77rem; color:var(--text-muted);">
                    ${escapeHtml(s.description)}<br>
                    <span class="skill-chip">${escapeHtml(s.skill_tag)}</span>
                    Est. Rs. ${Number(s.estimated_price || 0).toFixed(2)}
                  </div>
                </div>
              </label>
            `
            )
            .join("");
          servicesContainer.innerHTML = `<div class="checkbox-grid">${items}</div>`;

          servicesContainer.querySelectorAll("input[name='service_ids']").forEach((cb) => {
            cb.addEventListener("change", () => refreshMechanicsOnly(vehicleId));
          });
        }

        renderMechanics(data.mechanics);
      } catch (err) {
        console.error("Failed to fetch compatible services:", err);
      }
    };

    bookVehicleSelect.addEventListener("change", () => {
      loadVehicleCompatibility(bookVehicleSelect.value);
    });

    const bookDateInput = document.getElementById("bookDate");
    if (bookDateInput) {
      bookDateInput.addEventListener("change", () => {
        if (bookVehicleSelect.value) refreshMechanicsOnly(bookVehicleSelect.value);
      });
    }

    servicesContainer.querySelectorAll("input[name='service_ids']").forEach((cb) => {
      cb.addEventListener("change", () => refreshMechanicsOnly(bookVehicleSelect.value));
    });
  }
});
