const $ = (id) => document.getElementById(id);
const esc = (x) =>
  String(x)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const link = (u) =>
  `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(new URL(u).pathname === "/" ? "Strona główna" : new URL(u).pathname)} ↗</a>`;
const cards = (items) =>
  `<div class="trio">${items.map((i) => '<div class="card">' + i + "</div>").join("")}</div>`;
let report, aiData, full;
async function post(route, payload) {
  const res = await fetch(route, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok)
    throw Error(
      typeof data.detail === "string"
        ? data.detail
        : res.status === 422
          ? "Sprawdź dane w formularzu."
          : "Nie udało się połączyć z usługą. Spróbuj ponownie.",
    );
  return data;
}
$("search").onsubmit = async (e) => {
  e.preventDefault();
  const button = e.target.querySelector("button");
  button.disabled = true;
  $("landing").classList.add("busy");
  $("status").textContent =
    "Szukamy podstron w mapie witryny i linkach. Sprawdzamy ich treść…";
  try {
    report = await post("audit", { url: $("url").value });
    const r = report;
    $("summary").innerHTML =
      `<div><div class="mono">Wynik audytu · ${new Date(r.created * 1000).toLocaleDateString("pl")}</div><h1>${esc(r.host)}</h1><div class="score">${r.score}<span> / 100</span></div><p>Ocenione strony: ${r.count} · ${r.kinds.map(esc).join(", ")}</p>${r.partial || r.count < 3 ? "<p>Ograniczona próbka. Części stron nie udało się zbadać lub znaleźć.</p>" : ""}</div><div>${Object.entries(
        r.groups,
      )
        .map(
          ([k, v]) =>
            `<div class="metric">${esc(k)}<progress value="${v}" max="100"></progress><b>${v}</b></div>`,
        )
        .join(
          "",
        )}<p>Ocena dotyczy badanej próbki HTML. Odpowiedzi modeli pokazujemy osobno.</p></div>`;
    $("issues").innerHTML =
      cards(
        r.issues.map(
          (x, i) =>
            `<small>0${i + 1} / dotyczy ${x.count} z ${r.count} stron</small><h3>${esc(x.name)}</h3><p>${esc(x.fix)}</p>${link(x.url)}`,
        ),
      ) || "";
    if (!r.issues.length)
      $("issues").textContent =
        "W badanej próbce wszystkie kontrole wypadły pomyślnie.";
    $("brand").textContent = "Czy modele wskazują " + r.host + "?";
    $("answers").textContent =
      "Pytamy o markę „" + r.brand + "” bez podawania adresu strony…";
    if (r.demo) {
      $("email").value="test-"+crypto.randomUUID().slice(0,12)+"@example.org";
      $("email").readOnly=true;
      $("lead").querySelector(".consent").hidden=true;
      $("lead").querySelector('label[for=email]').textContent="Adres testowy";
      $("lead").querySelector('label[for=code]').textContent="Kod testowy";
      $("reset").textContent="Wygeneruj nowy kod";
      $("submit").textContent="Pokaż kod testowy";
      $("message").textContent="Tryb testowy. Kod pojawi się tutaj. Nie wysyłamy e-maili i nie zapisujemy zgłoszeń.";
    }
    if (r.local) {
      $("submit").textContent = "Otwórz pełny raport";
      $("message").textContent =
        "Podgląd lokalny bez wysyłki. Użyj testowego adresu e-mail.";
    }
    $("landing").hidden = true;
    $("results").hidden = false;
    window.scrollTo(0, 0);
    loadAI();
  } catch (err) {
    $("status").textContent = err.message;
    button.disabled = false;
    $("landing").classList.remove("busy");
  }
};
async function loadAI() {
  try {
    for (let i = 0; i < 12; i++) {
      const data = await post("ai", { id: report.id });
      if (!data.answers) {
        await new Promise((r) => setTimeout(r, 2000));
        continue;
      }
      aiData = data;
      if (!data.answers.length) break;
      $("answers").innerHTML =
        cards(
          data.answers.map(
            (x) =>
              `<small>${x.web ? "Z wyszukiwaniem" : "Bez wyszukiwania"}</small><h3>${x.name === "OpenAI" ? "OpenAI (API)" : esc(x.name)}</h3><b class="${x.match === true ? "good" : x.match === false ? "bad" : ""}">${esc(x.status)}</b><p>${esc((x.answer || "Brak pomiaru.").replaceAll("**", ""))}</p><div class="sub">${esc(x.model)}</div>`,
          ),
        ) +
        `<p class="sub">Jedna próba przez API dla nazwy „${esc(report.brand)}”. Porównujemy adres w odpowiedzi z domeną. Nie weryfikujemy opisu firmy. Wynik może różnić się od odpowiedzi w aplikacjach, w tym ChatGPT.</p><details><summary>Treść pytania</summary><p>${esc(data.prompt)}</p></details>`;
      return;
    }
  } catch {}
  $("answers").textContent =
    "Pomiar AI jest teraz niedostępny. Wynik audytu HTML pozostaje bez zmian.";
}
$("reset").onclick = () => {
  $("verify").hidden = true;
  $("code").required = false;
  $("code").value = "";
  $("email").readOnly = report.demo;
  $("contact").disabled = false;
  $("submit").textContent = report.demo?"Pokaż kod testowy":"Wyślij kod dostępu";
  $("message").textContent = "";
};
$("lead").onsubmit = async (e) => {
  e.preventDefault();
  $("submit").disabled = true;
  try {
    const data = await post("unlock", {
      id: report.id,
      email: $("email").value,
      contact: $("contact").checked,
      code: $("code").value,
    });
    if (data.sent) {
      $("verify").hidden = false;
      $("code").required = true;
      $("email").readOnly = true;
      $("contact").disabled = true;
      $("message").textContent = data.testCode ? "Wpisz kod testowy "+data.testCode+" w polu powyżej." : "Wpisz kod z wiadomości. Masz 10 minut.";
      $("code").focus();
      $("submit").textContent = "Otwórz raport";
      $("code").focus();
      return;
    }
    full = data;
    $("gate").hidden = true;
    showFull(data);
  } catch (err) {
    $("message").textContent = err.message;
  } finally {
    $("submit").disabled = false;
  }
};
function showFull(r) {
  $("full").innerHTML =
    `<div class="tools"><button id="print">Drukuj / zapisz PDF</button><button id="json">Pobierz JSON</button></div>
 <h2>Wyniki podstron</h2><p>Rozwiń wiersz, żeby sprawdzić, co znaleźliśmy na stronie i ile punktów przyznaliśmy w każdej grupie.</p>
 ${r.pages.map((p, i) => `<details ${i ? "" : "open"}><summary><span>${p.score}/100</span>${esc(p.kind)} · ${esc(new URL(p.url).pathname)}</summary><p>${esc(p.title)} · H1: ${p.headings}</p>${link(p.url)}${p.checks.map((c) => `<div class="check"><div><b class="${c.ok ? "good" : "bad"}">${c.ok ? "✓" : "×"} ${esc(c.name)}</b>${esc(c.group)} · ${c.ok ? c.w : 0}/${c.w} pkt</div><div>${esc(c.proof)}${c.ok ? "" : "<p>" + esc(c.fix) + "</p>"}</div></div>`).join("")}</details>`).join("")}
 <h2>Wszystkie zalecenia (${r.issues.length})</h2>
 ${r.issues.map((x) => `<details class="urls"><summary>${esc(x.name)} · ${x.urls.length} URL</summary><p>${esc(x.fix)}</p>${x.urls.map(link).join("")}</details>`).join("")}
 <h2>Tematy w adresach artykułów</h2><p>Wśród odkrytych adresów rozpoznaliśmy ${r.discovery["Artykuł"] || 0} potencjalnych artykułów. Szukamy słów występujących w przynajmniej trzech adresach. To trop do oceny powiązań, a nie dowód autorytetu tematycznego.</p>
 ${r.topics.map((t) => `<details class="urls"><summary>${esc(t.word)} · ${t.count} URL</summary>${t.examples.map(link).join("")}</details>`).join("") || "<p>Za mało powtarzających się słów, żeby wskazać grupy tematów.</p>"}
 <h2>Zakres badania</h2><p>Odkryte adresy poza stroną główną: ${r.found}. Żądania do serwisu: ${r.requests}/20. Ocenione strony: ${r.pages.length}/8.</p><p>${Object.entries(
   r.discovery,
 )
   .map(([k, n]) => esc(k) + " (" + n + ")")
   .join(" · ")}</p>${r.notes.map((x) => "<p>" + esc(x) + "</p>").join("")}`;
  $("full").hidden = false;
  $("full").scrollIntoView();
  $("json").onclick = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([JSON.stringify({ ...full, ai: aiData || full.ai }, null, 2)], {
        type: "application/json",
      }),
    );
    a.download = r.host + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  };
  $("print").onclick = () => window.print();
}
let closed = [];
window.onbeforeprint = () => {
  closed = [...document.querySelectorAll("details:not([open])")];
  closed.forEach((d) => (d.open = true));
};
window.onafterprint = () => closed.forEach((d) => (d.open = false));
