let state = { lang: "ru", history: [], cart: [], cost: {} },
  busy = false,
  recorder,
  recordTimer,
  lastVoice,
  menuSeq = 0;
const voiceLanguage = $("#voiceLanguage");
try {
  const saved = localStorage.getItem("mkVoiceLanguage");
  if (["ru", "kk", "auto"].includes(saved)) voiceLanguage.value = saved;
} catch {}
voiceLanguage.onchange = () => {
  try {
    localStorage.setItem("mkVoiceLanguage", voiceLanguage.value);
  } catch {}
};
const tr = (ru, kk) => (state.lang === "kk" ? kk : ru);
const act = (label, cmd, cls = "") =>
  '<button class="' +
  cls +
  '" data-cmd="' +
  esc(cmd) +
  '">' +
  esc(label) +
  "</button>";
const action = (name, inside, cls = "", title = "") =>
  '<button data-do="' +
  name +
  '" class="' +
  cls +
  '" title="' +
  esc(title) +
  '">' +
  inside +
  "</button>";
const idx = () => state.cart.reduce((n, i) => n + i.qty, 0);
function topbar() {
  document.documentElement.lang = state.lang;
  $("#nav").innerHTML =
    brand() +
    '<span class="location">' +
    icon("pin") +
    tr("Актобе", "Ақтөбе") +
    '</span><span class="grow"></span><div class="toggle">' +
    act("РУС", "/ru", state.lang === "ru" ? "current" : "") +
    act("ҚАЗ", "/kk", state.lang === "kk" ? "current" : "") +
    '</div><a class="oplink" href="/operator" title="' +
    tr("Вход оператора", "Операторға кіру") +
    '">' +
    icon("user") +
    "<span>" +
    tr("Оператор", "Оператор") +
    "</span></a>";
  $("#chathead").innerHTML =
    art("chef", "avatar") +
    '<div class="grow"><h2>' +
    tr("Помощник MK Family", "MK Family көмекшісі") +
    "</h2><small><i></i>" +
    (state.ai
      ? tr("Локальная нейросеть", "Жергілікті нейрожелі")
      : tr("Локальный режим · без ИИ", "Жергілікті режим · ЖИ жоқ")) +
    "</small></div>" +
    action(
      "new",
      icon("plus") + "<span>" + tr("Новый диалог", "Жаңа чат") + "</span>",
      "outline",
      tr("Новый диалог", "Жаңа чат"),
    ) +
    action(
      "basket",
      icon("cart") + "<b>" + idx() + "</b>",
      "mobile teal",
      tr("Корзина", "Себет"),
    );
  $(".toolbar").innerHTML =
    action(
      "menu",
      icon("menu") + tr("Меню ресторанов", "Мейрамханалар мәзірі"),
      "pill",
    ) +
    act(
      tr("Доставка", "Жеткізу"),
      tr("Условия доставки", "Жеткізу шарттары"),
      "pill",
    ) +
    (state.can_undo ? act(tr("Отменить изменение","Артқа қайтар"),"/undo","pill") : "") +
    act(tr("☆ Избранное","☆ Таңдаулылар"),"/favorites","pill") +
    act(
      tr("На компанию", "Көп адамға"),
      tr("Подберите обед на компанию", "Компанияға тамақ керек"),
      "pill",
    ) +
    act(
      tr("Позвать оператора", "Оператор"),
      tr("Оператор", "Оператор"),
      "pill",
    );
  $("#text").placeholder = tr("Напишите сообщение…", "Хабарлама жазыңыз…");
  $("#text").ariaLabel = tr("Сообщение", "Хабарлама");
  for (const [k, id, desc] of [
    ["paper", "attach", tr("Загрузить аудио", "Аудио жүктеу")],
    ["mic", "mic", tr("Голосовое сообщение", "Дауыстық хабарлама")],
    ["send", "send", tr("Отправить", "Жіберу")],
  ]) {
    const el = $("#" + id);
    el.innerHTML = icon(k);
    el.title = desc;
    el.ariaLabel = desc;
  }
  voiceLanguage.hidden = !state.voice;
  voiceLanguage.ariaLabel = tr("Язык записи", "Жазба тілі");
  voiceLanguage.title = voiceLanguage.ariaLabel + " · " + state.voice_model;
  $("#mic").classList.toggle("recording", !!recorder);
}
function starters() {
  const choices = [
    [
      "noodles",
      tr("До 5 000 ₸", "5 000 ₸ дейін"),
      tr("Подобрать обед", "Түскі ас таңдау"),
      tr("Хочу что-нибудь до 5000 тенге", "5000 теңгеге тамақ керек"),
    ],
    [
      "pizza",
      tr("Хочу пиццу", "Пицца керек"),
      tr("Посмотреть варианты", "Нұсқаларды көру"),
      tr("Хочу пиццу", "Пицца бар ма"),
    ],
    [
      "party",
      tr("На компанию", "Көп адамға"),
      tr("Собрать набор", "Жинақ құру"),
      tr(
        "Нас 6 человек, бюджет 20000 тенге",
        "6 адамға 20000 теңгеге тамақ керек",
      ),
    ],
    [
      "coffee",
      tr("Кофе и десерты", "Кофе мен десерт"),
      tr("Начать с кофе", "Кофеден бастау"),
      tr("Покажи кофе", "Кофе бар ма"),
    ],
  ];
  return (
    '<div class="starter">' +
    choices
      .map(
        ([pic, a, b, q]) =>
          '<button data-cmd="' +
          q +
          '">' +
          art(pic) +
          "<span><strong>" +
          a +
          "</strong><small>" +
          b +
          "</small></span>" +
          icon("chev") +
          "</button>",
      )
      .join("") +
    "</div>"
  );
}
function dishName(d) {
  return state.lang === "kk" && d.name_kk && d.name_kk !== d.name
    ? d.name_kk + " (" + d.name + ")"
    : d.name;
}
function dish(d, menu = false) {
  const saved = (state.favorites || []).includes(d.id);
  const hint = saved ? tr("Убрать из избранного","Таңдаулылардан өшіру") :
    tr("Сохранить в избранное в этом чате","Осы чатта таңдаулыларға сақтау");
  const pic =
    d.kind === "drink"
      ? "coffee"
      : d.kind === "sweet"
        ? "party"
        : d.name.toLowerCase().includes("пицц")
          ? "pizza"
          : "noodles";
  return (
    '<div class="dish">' +
    art(pic) +
    '<div class="grow"><strong>' +
    esc(dishName(d)) +
    "</strong><small>" +
    esc(
      d.review
        ? tr("Проверка состава · ", "Құрамды тексеру · ")
        : d.heat === "острое"
          ? tr("Острое · ", "Ащы · ")
          : d.note?.includes("острым пер")
            ? tr("С перцем · ", "Бұрышпен · ")
            : "",
    ) +
    esc(d.restaurant) +
    " · " +
    d.id +
    (d.portion ? " · " + esc(d.portion) : "") +
    "</small><b>" +
    (d.qty > 1 ? d.qty + " × " : "") +
    money(d.price) +
    (d.qty > 1 ? " = " + money(d.price*d.qty) : "") +
    "</b></div>" +
    (menu ? '<button class="info" data-cmd="' + d.id + '">i</button>' : "") +
    '<button class="star" title="'+hint+'" aria-label="'+hint+'" aria-pressed="'+saved+'" data-cmd="' +
    (saved ? "/unfav " : "/fav ") + d.id + '">' + (saved ? "★" : "☆") + "</button>" +
    act("+", "/add " + d.id + " " + (d.qty || 1), "add") +
    "</div>"
  );
}
function renderMessage(m, last) {
  const me = m.role === "me";
  const stampHTML =
    "<time>" + (m.ai ? tr("ИИ · ", "ЖИ · ") : "") + stamp(m.time) + (me ? icon("check2") : "") + "</time>";
  const cards = m.cards || [],
    buttons = m.buttons || [];
  let text = m.text;
  if (cards.length) {
    text = text
      .split("\n")
      .filter(
        (l) =>
          !cards.some((d) => l.includes(" · " + d.id)) && !/^\d+ × /.test(l),
      )
      .join("\n")
      .replace(/\n{2,}/g, "\n");
  }
  const link = !me && m.link?.startsWith("https://") && text.endsWith(m.link) ? m.link : "";
  const content = link ? esc(text.slice(0, -link.length)) +
    '<a class="link" rel="noreferrer noopener" target="_blank" href="' +
    esc(link) + '">' + esc(new URL(link).hostname) + " ↗</a>" : esc(text);
  const body = '<div class="bubble">' + content + stampHTML + "</div>";
  let controls = "";
  if (last && !me) {
    controls = buttons.map(([label, cmd]) => act(label, cmd, "pill")).join("");
    if (buttons.some(([, cmd]) => cmd === "/voice")) {
      controls += action("fixVoice", tr("Исправить", "Түзету"), "pill");
    }
    if (lastVoice && lastVoice.id === m.id) {
      for (const [code, title] of [["kk", "Қазақша"], ["ru", "По-русски"]]) {
        if (code !== lastVoice.language)
          controls += action("retry-" + code, "↻ " + title, "pill",
            tr("Распознать ту же запись заново", "Осы жазбаны қайта тану"));
      }
    }
  }
  return (
    '<div class="message ' +
    (me ? "me" : "") +
    '">' +
    body +
    (cards.length
      ? '<div class="dishes">' + cards.map((d) => dish(d)).join("") + "</div>"
      : "") +
    (controls ? '<div class="actions">' + controls + "</div>" : "") +
    "</div>"
  );
}
function thread() {
  let history = state.history;
  const date = history.length ? new Date(history.at(-1).time) : new Date();
  const day = (d) => d.toLocaleDateString("ru-RU", { timeZone: "Asia/Aqtobe" });
  const greeting =
    '<div class="bubble welcome"><h1>' +
    tr("Сәлем! Я помощник MK Family", "Сәлем! Мен MK Family көмекшісімін") +
    " <span>👋</span></h1>" +
    tr(
      "Подберу блюда из 8 ресторанов Актобе. Заказ и оплата тестовые. Что вам хочется сегодня?",
      "Ақтөбедегі 8 мейрамханадан тағам таңдаймын. Тапсырыс пен төлем сынақ ретінде жүреді. Не қалайсыз?",
    ) +
    "<time>" +
    stamp(date) +
    "</time></div>";
  $("#thread").innerHTML =
    '<div class="day">' +
    (day(date) === day(new Date()) ? tr("Сегодня", "Бүгін") : day(date)) +
    "</div>" +
    greeting +
    (!history.length ? starters() : "") +
    history.map((m, i) => renderMessage(m, i === history.length - 1)).join("");
  scrollEnd();
}
function scrollEnd() {
  let el = $("#thread");
  el.scrollTop = el.scrollHeight;
}
function basket() {
  const { cart, cost } = state;
  let html =
    '<div class="baskethead">' +
    icon("cart") +
    "<h2>" +
    tr("Корзина", "Себет") +
    "</h2><b>" +
    idx() +
    '</b><span class="grow"></span>' +
    action("closecart", icon("close"), "mobile") +
    "</div>";
  if (!cart.length)
    html +=
      '<div class="empty">' +
      art("bag") +
      "<h3>" +
      tr("Корзина пока пуста", "Себет әзірге бос") +
      "</h3><p>" +
      tr(
        "Добавьте блюда из меню или рекомендаций в чате",
        "Мәзірден немесе чаттан тағам қосыңыз",
      ) +
      "</p>" +
      action(
        "menu",
        tr("Открыть меню", "Мәзірді ашу") + icon("arrow"),
        "link",
      ) +
      "</div>";
  else
    html +=
      '<div class="cartrows"><h4>' +
      esc(cart[0].restaurant) +
      "</h4>" +
      cart
        .map(
          (i) =>
            '<div class="line"><strong>' +
            esc(dishName(i)) +
            "</strong><small>" +
            i.id +
            " · " +
            money(i.price) +
            '</small><div class="qty">' +
            act(
              "−",
              i.qty === 1
                ? "/remove " + i.id
                : "/set " + i.id + " " + (i.qty - 1),
            ) +
            i.qty +
            act("+", "/add " + i.id + " 1") +
            '<span class="grow"></span><b>' +
            money(i.qty * i.price) +
            "</b></div></div>",
        )
        .join("") +
      "</div>";
  const delivered = state.mode === "delivery" && cart.length;
  html +=
    '<div class="foot">' +
    (state.budget
      ? "<small>" +
        tr("Бюджет", "Бюджет") +
        " · " +
        money(state.budget) +
        "</small>"
      : "") +
    (delivered
      ? "<small>" +
        tr("Доставка", "Жеткізу") +
        " · " +
        (cost.fee === 0
          ? tr("бесплатно", "тегін")
          : state.zone
            ? tr(
                "от 600 ₸, уточнит оператор",
                "600 ₸ бастап, оператор нақтылайды",
              )
            : tr("уточните зону", "аймақты нақтылаңыз")) +
        "</small>"
      : "") +
    '<div class="total"><span>' +
    tr("Итого", "Барлығы") +
    "</span><b>" +
    (delivered && cost.fee === null && state.zone
      ? tr("от ", "кемінде ")
      : "") +
    money(cost.minimum || 0) +
    '</b></div><button class="primary" data-cmd="/checkout" ' +
    (!cart.length ? "disabled" : "") +
    ">" +
    tr("Оформить заказ", "Тапсырыс беру") +
    icon("arrow") +
    "</button></div>";
  $("#basket").innerHTML = html;
  $("#delivery").innerHTML =
    "<h3>" +
    tr("Доставка по Актобе", "Ақтөбеге жеткізу") +
    "</h3><p>" +
    tr("Ежедневно с 10:00 до 24:00", "Күн сайын 10:00–24:00") +
    "</p><p>" +
    tr("Бесплатно от ", "Тегін, кемінде ") +
    "<b>7 000 ₸</b></p>" +
    act(
      tr("Условия доставки", "Жеткізу шарттары"),
      tr("Условия доставки", "Жеткізу шарттары"),
      "link",
    ) +
    art("scooter");
}
function render(data) {
  if (data.history.at(-1)?.id !== lastVoice?.id) lastVoice = null;
  state = data;
  topbar();
  basket();
  thread();
}
function pending(label) {
  if (label)
    $("#thread").insertAdjacentHTML(
      "beforeend",
      renderMessage({ role: "me", text: label, time: new Date() }, false),
    );
  $("#thread").insertAdjacentHTML(
    "beforeend",
    '<div class="bubble dots"><i></i><i></i><i></i></div>',
  );
  scrollEnd();
}
async function send(text, label = "", blob = null, language = voiceLanguage.value) {
  if (busy || recorder || askingMic || (!blob && !text.trim())) return;
  busy = true;
  $("#send").disabled = true;
  voiceLanguage.disabled = true;
  if (blob) voiceStatus(tr("Распознаю речь… Проверьте текст перед отправкой.","Сөзді танып жатырмын… Мәтінді тексеріңіз."));
  const visible = label || text;

  if (blob || text != "/new") pending(visible);
  const body = blob || { text, id: crypto.randomUUID(), label };
  try {
    let r;
    try {
      r = await api(blob ? "/api/voice?language=" + language : "/api/chat", body);
    } catch (e) {
      if (e.status || blob) throw e;
      r = await api("/api/chat", body);
    }
    const reply = r.history.at(-1);
    // Only the last unconfirmed recording stays in this tab, never in storage.
    lastVoice = blob && (r.retry_voice || reply?.buttons?.some(([, cmd]) => cmd === "/voice"))
      ? { blob, language, id: reply.id } : null;
    render(r);
  } catch (e) {
    thread();
    toast(
      e.status === 429
        ? tr("Слишком часто. Подождите минуту.", "Бір минут күтіңіз.")
        : blob
          ? tr(
              "Не удалось распознать аудио. Отправьте текст.",
              "Аудио танылмады. Мәтін жіберіңіз.",
            )
          : tr(
              "Проверьте соединение и обновите чат.",
              "Байланысты тексеріп, чатты жаңартыңыз.",
            ),
    );
    if (!blob && !text.startsWith("/")) $("#text").value = text;
  } finally {
    busy = false;
    if (blob) voiceStatus("");
    $("#send").disabled = false;
    voiceLanguage.disabled = false;
  }
}
async function menu() {
  $("#menu .modalhead").innerHTML =
    "<h2>" +
    tr("Меню ресторанов", "Мейрамханалар мәзірі") +
    "</h2>" +
    action("close", icon("close"));
  $("#search").placeholder = tr("Поиск блюда или ID", "Тағам немесе ID");
  $("#menu").showModal();
  await catalog(true);
}
async function catalog(init = false) {
  const seq = ++menuSeq;
  let q = $("#search").value,
    r = $("#restaurant").value,
    c = $("#category").value;
  try {
    const data = await api(
      "/api/menu?" + new URLSearchParams({ q, restaurant: r, category: c }),
    );
    if (seq !== menuSeq) return;
    const options = (a, first, sel, labels = {}) =>
      '<option value="">' +
      first +
      "</option>" +
      a
        .map(
          (x) =>
            '<option value="' + esc(x) + '" ' +
            (sel === x ? "selected" : "") +
            ">" +
            esc(labels[x] || x) +
            "</option>",
        )
        .join("");
    if (init)
      $("#restaurant").innerHTML = options(
        data.restaurants.map((i) => i.name),
        tr("Все рестораны", "Барлық мейрамханалар"),
        r,
      );
    $("#category").innerHTML = options(
      data.categories,
      tr("Все категории", "Барлық санаттар"),
      c,
      tr({}, data.categories_kk),
    );
    $("#catalog").innerHTML =
      "<small>" +
      data.items.length +
      tr(" поз. · Меню от ", " тағам · Мәзір ") +
      data.updated.split("-").reverse().join(".") +
      tr(". Итог подтвердит оператор.", ". Оператор нақтылайды.") +
      "</small>" +
      data.items.map((i) => dish(i, true)).join("");
    $("#catalog").scrollTop = 0;
  } catch {
    toast(tr("Меню недоступно", "Мәзір қолжетімсіз"));
  }
}
let debounce;
$("#search").oninput = () => {
  clearTimeout(debounce);
  $("#category").value = "";
  debounce = setTimeout(() => catalog(), 200);
};
$("#restaurant").onchange = () => {
  $("#category").value = "";
  catalog();
};
$("#category").onchange = () => catalog();
$("#entry").onsubmit = (e) => {
  e.preventDefault();
  if (!busy && !recorder && !askingMic) {
    send($("#text").value);
    $("#text").value = "";
  }
};
function canVoice() {
  if (!state.voice) {
    toast(
      tr(
        "Для голоса запустите setup_voice.bat и перезапустите бота. Сейчас доступен текст.",
        "Дауыс үшін setup_voice.bat іске қосып, ботты қайта қосыңыз. Мәтін жазыңыз.",
      ),
    );
    return false;
  }
  return true;
}
$("#file").onchange = (e) => {
  let f = e.target.files[0];
  if (f && f.size <= 8388608) {
    // Chromium may label an audio-only WebM file as video/webm.
    const types = { webm: "webm", ogg: "ogg", opus: "opus", m4a: "mp4",
      mp3: "mpeg", flac: "flac", wav: "wav" };
    const extension = f.name.toLowerCase().split(".").pop();
    if (Object.hasOwn(types, extension)) {
      f = f.slice(0, f.size, "audio/" + types[extension]);
    }
    send("", tr("Аудиозапись", "Аудиожазба"), f);
  } else if (f) toast("Макс. 8 МБ");
  e.target.value = "";
};
$("#attach").onclick = () => {
  if (!busy && !recorder && !askingMic && canVoice()) $("#file").click();
};
let askingMic = false, discardVoice = false;
const voicePanel = $("#recordPanel");
function voiceStatus(text, canCancel=false) {
  voicePanel.hidden = !text;
  $("#recordLabel").textContent = text;
  $("#discard").hidden = !canCancel;
  $("#discard").textContent = tr("Отменить", "Бас тарту");
  $("#level").hidden = !canCancel;
}
function stopMic(cancel) {
  if (!recorder) return;
  discardVoice = cancel;
  if (recorder.state !== "inactive") recorder.stop();
}
$("#discard").onclick = () => stopMic(true);
document.addEventListener("keydown", ev => {
  if (ev.key === "Escape" && recorder) stopMic(true);
});
window.addEventListener("pagehide", () => stopMic(true));
$("#mic").onclick = async () => {
  if (recorder) { stopMic(false); return; }
  if (!canVoice() || busy || askingMic) return;
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    toast(tr("Откройте чат через 127.0.0.1 или HTTPS в Chrome или Edge. Можно прикрепить аудиофайл.",
      "Чатты Chrome не Edge арқылы 127.0.0.1 немесе HTTPS мекенжайында ашыңыз. Аудиофайл тіркеуге болады."));
    return;
  }
  let stream, context, timer;
  function cleanMic() {
    clearTimeout(recordTimer);
    clearInterval(timer);
    stream?.getTracks().forEach(t => t.stop());
    context?.close().catch(()=>{});
    askingMic = false;
    recorder = null;
    $("#mic").disabled = $("#send").disabled = $("#attach").disabled = false;
    voiceLanguage.disabled = false;
    voiceStatus("");
    topbar();
  }
  try {
    askingMic = true;
    $("#mic").disabled = $("#attach").disabled = $("#send").disabled = true;
    voiceLanguage.disabled = true;
    voiceStatus(tr("Ожидаю доступ к микрофону…","Микрофонға рұқсат күтіп тұрмын…"));
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {channelCount: {ideal: 1}, echoCancellation: true,
        noiseSuppression: false, autoGainControl: false},
    });
    const mimeType = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus",
      "audio/mp4"].find(type => MediaRecorder.isTypeSupported?.(type));
    const active = new MediaRecorder(stream, mimeType
      ? {mimeType, audioBitsPerSecond: 64000} : undefined);
    const parts = [];
    let analyser, samples, peak=0;
    try {
      context = new AudioContext();
      analyser = context.createAnalyser();
      analyser.fftSize = 1024;
      samples = new Float32Array(analyser.fftSize);
      context.createMediaStreamSource(stream).connect(analyser);
      context.resume().catch(()=>{});
    } catch { analyser=null; }
    discardVoice=false;
    const start=performance.now();
    function tick(){
      const sec=Math.floor((performance.now()-start)/1000);
      if(analyser){
        analyser.getFloatTimeDomainData(samples);
        const rms=Math.sqrt(samples.reduce((s,v)=>s+v*v,0)/samples.length);
        peak=Math.max(peak,rms);
        $("#level").value=Math.min(1,rms*10);
      }
      const quiet=analyser && sec>2 && peak<0.001;
      const msg=quiet ? tr("Почти не слышно","Дыбыс өте әлсіз") : tr("Идёт запись","Жазылуда");
      voiceStatus(msg+" · "+Math.floor(sec/60)+":"+String(sec%60).padStart(2,"0")+" / 1:00",true);
      $("#level").hidden=!analyser;
    }
    active.ondataavailable=e=>{if(e.data.size)parts.push(e.data);};
    active.onerror=()=>{discardVoice=true;cleanMic();toast(tr("Ошибка записи. Проверьте микрофон.","Жазу қатесі. Микрофонды тексеріңіз."));};
    active.onstop=()=>{
      if(recorder!==active)return;
      const file=new Blob(parts,{type:active.mimeType || parts[0]?.type});
      cleanMic();
      if(discardVoice)return;
      if(!file.size || performance.now()-start<200){
        toast(tr("Слишком короткая запись. Повторите фразу.","Жазба тым қысқа. Қайталаңыз."));
        return;
      }
      send("",tr("Голосовое сообщение","Дауыстық хабарлама"),file);
    };
    recorder=active;
    active.start();
    askingMic=false;
    $("#mic").disabled=false;
    $("#mic").innerHTML=icon("stop");
    $("#mic").title=$("#mic").ariaLabel=tr("Остановить запись","Жазуды тоқтату");
    $("#mic").classList.add("recording");
    $("#text").placeholder=tr("Стоп для отправки","Жіберу үшін тоқтатыңыз");
    tick();
    timer=setInterval(tick,120);
    recordTimer=setTimeout(()=>stopMic(false),60000);
  } catch(e){
    cleanMic();
    toast(e.name==="NotAllowedError" ? tr("Разрешите микрофон в настройках сайта и в разделе Windows «Конфиденциальность и безопасность → Микрофон».",
      "Сайт параметрлерінде және Windows жүйесінде микрофонға рұқсат беріңіз.")
      : e.name==="NotFoundError" ? tr("Микрофон не найден. Подключите его или прикрепите аудио.","Микрофон табылмады. Аудиофайл тіркеңіз.")
      : tr("Проверьте микрофон и закройте другие приложения, использующие его.","Микрофонды тексеріп, оны пайдаланатын қолданбаларды жабыңыз."));
  }
};
document.addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b || busy || recorder || askingMic) return;
  if (b.dataset.cmd) {
    const cmd = b.dataset.cmd;
    let l = b.textContent;
    if (cmd.startsWith("/fav ")) l=tr("Запомни ","Сақта ")+cmd.split(" ")[1];
    if (cmd.startsWith("/unfav ")) l=tr("Убрать из избранного ","Таңдаулылардан өшіру ")+cmd.split(" ")[1];
    if (cmd.startsWith("/add"))
      l = tr("Добавить ", "Қосу ") + cmd.split(" ")[1];
    if (cmd.startsWith("/set")) l = tr("Количество ", "Саны ") + cmd.slice(5);
    if (cmd.startsWith("/remove"))
      l = tr("Удалить ", "Өшіру ") + cmd.split(" ")[1];
    document.querySelector("dialog[open]")?.close();
    document.body.classList.remove("showcart");
    send(cmd, l);
    return;
  }
  switch (b.dataset.do) {
    case "fixVoice": {
      const message = state.history.at(-2);
      if (message?.role === "me" && message.text.startsWith("🎙 ")) {
        $("#text").value = message.text.slice("🎙 ".length);
        $("#text").focus();
      }
      break;
    }
    case "retry-kk":
    case "retry-ru":
      if (lastVoice) send("", tr("Повторное распознавание…", "Қайта тану…"),
        lastVoice.blob, b.dataset.do.slice(6));
      break;
    case "menu":
      menu();
      break;
    case "close":
      b.closest("dialog").close();
      break;
    case "basket":
      document.body.classList.add("showcart");
      break;
    case "closecart":
      document.body.classList.remove("showcart");
      break;
    case "new":
      $("#reset").innerHTML =
        "<h2>" +
        tr("Начать новый диалог?", "Жаңа чат бастаймыз ба?") +
        "</h2><p>" +
        tr(
          "История и корзина очистятся. Отправленные заказы останутся у оператора.",
          "Чат пен себет тазарады. Жіберілген тапсырыстар операторда қалады.",
        ) +
        '</p><div class="actions">' +
        action("close", tr("Назад", "Артқа"), "outline") +
        act(tr("Начать заново", "Қайта бастау"), "/new", "primary") +
        "</div>";
      $("#reset").showModal();
  }
});
async function syncChat() {
  if (busy || recorder || askingMic || document.hidden) return;
  try {
    const data = await api("/api/state");
    if (
      !busy &&
      !recorder && !askingMic &&
      (!$("#nav").children.length ||
        data.history.at(-1)?.id !== state.history.at(-1)?.id)
    )
      render(data);
  } catch {
    toast("Сервер недоступен · Сервер қолжетімсіз");
  }
}
syncChat();
setInterval(syncChat, 6000);
