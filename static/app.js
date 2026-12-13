"use strict";
/* Frontend vanilla de Tutorat RDV : parle à l'API JSON (/api/...).
   Le token de session est conservé en sessionStorage (effacé à la
   fermeture de l'onglet) et envoyé en en-tête Authorization: Bearer. */

const $ = (sel) => document.querySelector(sel);
let token = sessionStorage.getItem("tutorat_token");
let me = null;

function message(text, ok = true) {
  const el = $("#message");
  el.textContent = text;
  el.className = ok ? "ok" : "err";
}

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(path, { ...options, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.erreur || `Erreur ${res.status}`);
  return data;
}

const fmtDate = (iso) =>
  new Date(iso + "Z").toLocaleString("fr-FR", {
    weekday: "short", day: "numeric", month: "short",
    hour: "2-digit", minute: "2-digit", timeZone: "UTC",
  }) + " (UTC)";

function esc(text) {
  const div = document.createElement("div");
  div.textContent = text ?? "";
  return div.innerHTML;
}

/* ---------- session ---------- */

async function refreshSession() {
  me = null;
  if (token) {
    try { me = await api("/api/moi"); }
    catch { token = null; sessionStorage.removeItem("tutorat_token"); }
  }
  $("#auth-section").hidden = Boolean(me);
  $("#tutor-section").hidden = !(me && me.role === "tuteur");
  $("#bookings-section").hidden = !me;
  $("#session-bar").innerHTML = me
    ? `<span>Connecté : <strong>${esc(me.nom)}</strong> (${esc(me.role)})</span>
       <button id="logout" type="button">Se déconnecter</button>`
    : "";
  const logout = $("#logout");
  if (logout) logout.onclick = async () => {
    await api("/api/auth/deconnexion", { method: "POST" }).catch(() => {});
    token = null; sessionStorage.removeItem("tutorat_token");
    message("Déconnecté.");
    await refreshAll();
  };
}

function onAuth(result) {
  token = result.token;
  sessionStorage.setItem("tutorat_token", token);
  message(`Bienvenue, ${result.utilisateur.nom} !`);
  refreshAll();
}

$("#login-form").onsubmit = async (e) => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target));
  try { onAuth(await api("/api/auth/connexion", { method: "POST", body: JSON.stringify(d) })); }
  catch (err) { message(err.message, false); }
};

$("#register-form").onsubmit = async (e) => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target));
  try { onAuth(await api("/api/auth/inscription", { method: "POST", body: JSON.stringify(d) })); }
  catch (err) { message(err.message, false); }
};

/* ---------- tuteurs & créneaux ---------- */

async function loadTutors(params = {}) {
  const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v));
  const tutors = await api(`/api/tuteurs?${qs}`);
  $("#tutors").innerHTML = tutors.length ? tutors.map((t) => `
    <li>
      <div>
        <strong>${esc(t.nom)}</strong>
        <span class="badge">${esc(t.matiere)} · ${esc(t.niveau)}</span>
        <div class="meta">${t.tarif_h} €/h · ${esc(t.ville || "en ligne")}
          ${t.note_moyenne ? `· ★ ${t.note_moyenne} (${t.nb_avis} avis)` : ""}
          · ${t.creneaux_libres} créneau(x) libre(s)</div>
        <div class="meta">${esc(t.bio)}</div>
      </div>
      <button type="button" class="secondary" data-tutor="${t.id}">Voir ses créneaux</button>
    </li>`).join("")
    : "<li>Aucun tuteur ne correspond à ces critères.</li>";
  document.querySelectorAll("[data-tutor]").forEach((btn) => {
    btn.onclick = () => loadSlots({ tutor_id: btn.dataset.tutor });
  });
}

async function loadSlots(params = {}) {
  const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v));
  const slots = await api(`/api/creneaux?${qs}`);
  $("#slots").innerHTML = slots.length ? slots.map((s) => `
    <li>
      <div>
        <strong>${esc(s.matiere || "Tutorat")} avec ${esc(s.tuteur_nom)}</strong>
        <div class="meta">${fmtDate(s.debut)} → ${fmtDate(s.fin)} · ${esc(s.lieu)}
          ${s.tarif_h != null ? `· ${s.tarif_h} €/h` : ""}</div>
      </div>
      <button type="button" data-book="${s.id}">Réserver</button>
    </li>`).join("")
    : "<li>Aucun créneau libre pour le moment.</li>";
  document.querySelectorAll("[data-book]").forEach((btn) => {
    btn.onclick = async () => {
      if (!me) return message("Connectez-vous (compte élève) pour réserver.", false);
      try {
        await api("/api/reservations", {
          method: "POST", body: JSON.stringify({ slot_id: Number(btn.dataset.book) }),
        });
        message("Créneau réservé ! Retrouvez-le dans « Mes réservations ».");
        await refreshAll();
      } catch (err) {
        // 409 = quelqu'un vient de prendre le créneau : proposer la liste d'attente.
        if (confirm(`${err.message}\nRejoindre la liste d'attente ?`)) {
          try {
            const r = await api(`/api/creneaux/${btn.dataset.book}/liste-attente`, { method: "POST" });
            message(`Vous êtes n°${r.position} sur la liste d'attente.`);
          } catch (e2) { message(e2.message, false); }
        }
        await loadSlots();
      }
    };
  });
}

$("#search-form").onsubmit = async (e) => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target));
  try {
    await loadTutors(d);
    await loadSlots({ matiere: d.matiere, niveau: d.niveau });
  } catch (err) { message(err.message, false); }
};

/* ---------- espace tuteur ---------- */

$("#profile-form").onsubmit = async (e) => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target));
  d.tarif_h = Number(d.tarif_h);
  try {
    await api("/api/profil-tuteur", { method: "PUT", body: JSON.stringify(d) });
    message("Profil publié.");
    await loadTutors();
  } catch (err) { message(err.message, false); }
};

$("#slot-form").onsubmit = async (e) => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target));
  try {
    await api("/api/creneaux", { method: "POST", body: JSON.stringify(d) });
    message("Créneau publié.");
    await loadSlots();
  } catch (err) { message(err.message, false); }
};

$("#recurring-form").onsubmit = async (e) => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target));
  d.duree_minutes = Number(d.duree_minutes);
  d.semaines = Number(d.semaines);
  try {
    const r = await api("/api/creneaux/recurrents", { method: "POST", body: JSON.stringify(d) });
    message(`${r.crees.length} créneau(x) créé(s), ${r.ignores_conflit} ignoré(s) pour conflit.`);
    await loadSlots();
  } catch (err) { message(err.message, false); }
};

/* ---------- mes réservations ---------- */

async function loadBookings() {
  if (!me) return;
  const bookings = await api("/api/mes-reservations");
  $("#bookings").innerHTML = bookings.length ? bookings.map((r) => `
    <li>
      <div>
        <strong>${esc(r.matiere || "Tutorat")} — ${esc(r.tuteur_nom)} / ${esc(r.eleve_nom)}</strong>
        <span class="badge ${r.statut === "annulee" ? "annulee" : ""}">${esc(r.statut)}</span>
        <div class="meta">${fmtDate(r.debut)} → ${fmtDate(r.fin)} · ${esc(r.lieu)}</div>
      </div>
      ${r.statut === "confirmee"
        ? `<button type="button" class="danger" data-cancel="${r.id}">Annuler</button>` : ""}
    </li>`).join("")
    : "<li>Aucune réservation pour le moment.</li>";
  document.querySelectorAll("[data-cancel]").forEach((btn) => {
    btn.onclick = async () => {
      try {
        const r = await api(`/api/reservations/${btn.dataset.cancel}/annuler`, { method: "POST" });
        message(r.promu_depuis_liste_attente
          ? "Réservation annulée — le créneau a été attribué à la liste d'attente."
          : "Réservation annulée, créneau de nouveau libre.");
        await refreshAll();
      } catch (err) { message(err.message, false); }
    };
  });
}

$("#export-ics").onclick = async () => {
  // L'export exige le token : on récupère le fichier en blob plutôt qu'un lien direct.
  const res = await fetch("/api/export.ics", {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) return message("Export impossible.", false);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = "tutorat-rdv.ics";
  a.click();
  URL.revokeObjectURL(url);
};

async function refreshAll() {
  await refreshSession();
  await Promise.all([loadTutors(), loadSlots(), loadBookings()]);
}

refreshAll().catch((err) => message(err.message, false));
