let data,
  tab = "all",
  selected;
const states = {
  new: "Новые",
  confirmed: "Подтверждены",
  cooking: "Готовятся",
  done: "Завершены",
  cancelled: "Отменены",
};
const names = {
  new: "Новая",
  confirmed: "Подтверждена",
  cooking: "Готовится",
  done: "Завершена",
  cancelled: "Отменена",
};
const labels = {
  confirmed: "Подтвердить",
  cooking: "Начать готовить",
  done: "Завершить",
  cancelled: "Отменить",
  paid: "Отметить оплату",
  payment: "Ссылка на оплату",
  tracking: "Отслеживание курьера",
  message: "Отправить",
  fee: "Уточнить тариф",
};
function nav(logged) {
  $("nav").innerHTML =
    brand() +
    '<span class="location">Панель оператора</span><div class="grow"></div><a class="oplink" href="/" title="Чат">' +
    icon("chat") +
    "<span>Чат</span></a>" +
    (logged
      ? '<button id="logout" title="Выйти">' + icon("logout") + "</button>"
      : "");
  $("#login").hidden = logged;
  $("#desk").hidden = !logged;
  if (logged)
    $("#logout").onclick = async () => {
      await api("/api/logout", {});
      $("#detail").close();
      location.reload();
    };
}
const tag = (t) =>
  '<span class="tag ' + t.status + '">' + names[t.status] + "</span>";
const amount = (d) =>
  d.total != null ? money(d.total) : "от " + money(d.minimum);
const when = (t) =>
  new Date(t).toLocaleDateString("ru-RU", {
    timeZone: "Asia/Aqtobe",
    month: "2-digit",
    day: "2-digit",
  }) +
  " · " +
  stamp(t);
const how = (d) => (d.mode === "pickup" ? "Самовывоз" : "Доставка");
const lines = (d) => d.items.map((i) => i.qty + " × " + esc(i.name)).join("\n");
function ticket(t) {
  const d = t.data;
  return (
    '<button class="panel ticket" data-key="' +
    t.code +
    '"><div class="rowhead"><small>' +
    t.code +
    "</small>" +
    tag(t) +
    "</div><h3>" +
    (d.diet || t.hold ? "⚠ Проверка состава · " : "") +
    esc(d.restaurant || "Вопрос оператору") +
    "</h3><p>" +
    (d.items ? lines(d) : esc(d.question)) +
    '</p><div class="rowhead"><small>' +
    esc(t.channel) +
    " · " +
    when(t.created) +
    "</small>" +
    (d.items ? "<b>" + amount(d) + "</b>" : "") +
    "</div>" +
    (d.items
      ? "<small>" +
        how(d) +
        " · " +
        when(d.time) +
        " · " +
        (t.paid ? "Оплачено" : "Не оплачено") +
        "</small>"
      : "") +
    "</button>"
  );
}
function connection(channel) {
  const pane = $("#connection");
  pane.hidden = !channel;
  if (!channel) return;
  const times = t => t ? when(t*1000) : "пока нет";
  const status = {submitted:"принят провайдером",sent:"отправлен",queued:"в очереди",
    read:"прочитан",delivered:"доставлен",failed:"ошибка",undelivered:"не доставлен",
    uncertain:"статус не подтверждён",sending:"отправляется"};
  const tips = {"63015":"Повторите join в Sandbox.", "63016":"Нужно входящее сообщение с телефона.",
    "20003":"Проверьте ключи проекта.",window:"Закрылось окно ответа WhatsApp.",
    network:"Проверьте интернет.", "63038":"Проверьте лимит отправки аккаунта.",
    "20429":"Достигнут лимит отправки. Ответ в очереди."};
  const warn = ["failed","undelivered","uncertain"].includes(channel.status);
  pane.classList.toggle("warn",warn);
  pane.textContent = "WhatsApp · "+channel.channel+"   /   Последнее входящее "+times(channel.inbound)+
    "   /   В обработке "+channel.pending+"   /   В очереди "+channel.queue+
    "\nПоследний ответ · "+(status[channel.status] || "ещё нет")+
    "   /   Последняя подтверждённая доставка "+times(channel.delivery)+
    (channel.error ? "\n"+channel.error+" · "+(tips[channel.error] || "Проверьте журнал провайдера.") : "");
}
function draw() {
  connection(data.channel);
  const ts = data.tickets;
  $("#tabs").innerHTML = Object.entries({
    all: "Все",
    ...states,
    help: "Обращения",
    stats: "Аналитика",
  })
    .map(
      ([k, v]) =>
        '<button class="pill ' +
        (tab === k ? "active" : "") +
        '" data-tab="' +
        k +
        '">' +
        (k === "stats" ? icon("chart") : "") +
        v +
        (k === "stats" ? "" : " · " + ts.filter((t) => match(t, k)).length) +
        "</button>",
    )
    .join("");
  $("#errors").textContent = data.errors
    .map((e) => e.channel + " · " + e.status + " · " + e.error + " × " + e.n)
    .join(" / ");
  $("#analytics").hidden = tab !== "stats";
  $("#orders").hidden = tab === "stats";
  if (tab === "stats") {
    analysis();
    return;
  }
  $("#orders").innerHTML =
    ts
      .filter((t) => match(t, tab))
      .map(ticket)
      .join("") ||
    '<div class="panel zero">' +
      art("bag") +
      "<h2>Здесь пока пусто</h2><p>После подтверждения в чате заказ появится в разделе «Новые».</p></div>";
}
function match(t, k) {
  return k === "all" || k === t.status || (k === "help" && t.kind === "help");
}
function analysis() {
  const metrics = [
    ["Заказы", data.count],
    ["Средний чек по блюдам", money(data.avg)],
    [
      "Принятые дополнения",
      data.offers
        ? Math.round((100 * data.accepted) / data.offers) +
          "% · " +
          data.accepted +
          " из " +
          data.offers
        : "Нет предложений",
    ],
  ];
  const headers = [
    "Рестораны",
    "Блюда, шт.",
    "Частые запросы",
    "Нет точного совпадения",
    "По часам Актобе",
    "Причины затруднений",
  ];
  const desc = {
    budget: "Бюджет",
    diet: "Пищевые ограничения",
    policy: "Правила безопасности",
    card: "Платёжные данные",
    time: "Время",
    quantity: "Количество",
    restaurants: "Разные рестораны",
    format: "Формат",
    processing: "Обработка",
    stale: "Нужно обновить итог",
    audio: "Голос",
    office: "Обед",
    party: "Праздник",
  };
  $("#analytics").innerHTML =
    '<p>Все взаимодействия этой установки, включая тестовые. Отменённые заказы исключены из чека и рейтингов. Валюта — тенге. Это не отчёт о продажах MK Family.</p><div class="stats">' +
    metrics
      .map(
        ([a, b]) =>
          '<div class="panel"><small>' +
          a +
          "</small><strong>" +
          b +
          "</strong></div>",
      )
      .join("") +
    data.stats
      .map(
        (group, i) =>
          '<div class="panel"><h3>' +
          headers[i] +
          "</h3>" +
          (group
            .map(
              ([k, v]) =>
                '<div class="listrow"><span>' +
                esc(desc[k] || k) +
                "</span><b>" +
                v +
                "</b></div>",
            )
            .join("") || "<small>Нет данных</small>") +
          "</div>",
      )
      .join("") +
    "</div>";
}
const btn = (a, cls = "outline") =>
  '<button data-act="' + a + '" class="' + cls + '">' + labels[a] + "</button>";
function detail(t) {
  selected = t;
  const d = t.data;
  let html =
    '<div class="modalhead"><h2>' +
    t.code +
    "</h2>" +
    tag(t) +
    '<button id="close">' +
    icon("close") +
    "</button></div><small>" +
    esc(t.channel) +
    " · " +
    when(t.created) +
    "</small>";
  if (d.diet || t.hold) html += '<p class="diet-alert">Проверьте состав и риск контакта с аллергеном на кухне. Ответьте клиенту до закрытия обращения. Если безопасность неизвестна, сообщите об этом.</p>';
  if (d.items) {
    html +=
      "<h3>" +
      esc(d.restaurant) +
      "</h3><p>" +
      esc(d.branch) +
      "</p>" +
      d.items
        .map(
          (i) =>
            '<div class="listrow"><span>' +
            i.qty +
            " × " +
            esc(i.name) +
            "<small>" +
            i.id +
            " · " +
            money(i.price) +
            "</small></span><b>" +
            money(i.qty * i.price) +
            "</b></div>",
        )
        .join("") +
      '<div class="confirmrow"><b>' +
      how(d) +
      " · " +
      when(d.time) +
      "</b><p>" +
      esc(d.address) +
      (d.zone === "city" ? " · город" : d.zone ? " · пригород" : "") +
      "</p><p>Блюда " +
      money(d.subtotal) +
      " · Доставка " +
      (d.fee === null ? "уточнить" : money(d.fee)) +
      "</p><b>Итого " +
      amount(d) +
      "</b>" +
      (d.budget ? "<p>Бюджет " + money(d.budget) + "</p>" : "") +
      "<p>" +
      { cash: "Наличные", card: "Карта", kaspi: "Kaspi" }[d.payment] +
      " · " +
      (t.paid ? "Оплачено" : "Не оплачено") +
      "</p></div><p>Комментарий · " +
      esc(d.comment) +
      "</p>";
    if (t.status === "new" && d.fee !== 0) {
      html +=
        '<div class="controls"><input id="fee" type="number" min="600" placeholder="Стоимость доставки, ₸">' +
        btn("fee") +
        "</div>";
      if (d.fee_ack === false)
        html += "<p>Ожидаем согласие клиента на тариф.</p>";
    }
    if (["confirmed","cooking"].includes(t.status) &&
        ((data.payment_links && !t.paid) || (data.tracking_links && d.mode==="delivery"))) {
      html += '<div class="controls"><input id="externalUrl" type="url" placeholder="HTTPS-ссылка от сервиса" maxlength="500">' +
        (data.payment_links && !t.paid ? btn("payment") : "") +
        (data.tracking_links && d.mode==="delivery" ? btn("tracking") : "") + "</div>";
    }
    const next = { new: "confirmed", confirmed: "cooking", cooking: "done" }[
      t.status
    ];
    html +=
      '<div class="controls">' +
      (next
        ? (d.fee !== null && d.fee_ack !== false ? btn(next, "primary") : "") +
          btn("cancelled", "outline warn")
        : "") +
      (!t.paid && ["done", "cooking", "confirmed"].includes(t.status)
        ? btn("paid")
        : "") +
      "</div>";
  } else
    html +=
      "<h3>" +
      (d.diet ? "Проверка состава" : "Обращение") +
      "</h3><p>" +
      esc(d.question) +
      "</p>" +
      (t.status === "new" ? btn("done") : "");
  html +=
    '<div class="controls"><input id="answer" maxlength="500" placeholder="Сообщение клиенту">' +
    btn("message", "primary") +
    "</div>";
  $("#detail").innerHTML = html;
  if (!$("#detail").open) $("#detail").showModal();
  $("#close").onclick = () => $("#detail").close();
}
async function run(a) {
  if (
    (["cancelled", "paid", "confirmed","tracking","payment"].includes(a) || (a==="done" && selected.data.diet)) &&
    !confirm(labels[a] + " · " + selected.code + "?")
  )
    return;
  const payload = { version: selected.updated, action: a };
  if (a === "fee") payload.fee = Number($("#fee").value);
  if (a === "payment" || a === "tracking") payload.message = $("#externalUrl").value;
  if (a === "message") payload.message = $("#answer").value;
  try {
    data = await api("/api/operator/" + selected.code, payload);
    draw();
    if (a === "message" || a === "fee")
      detail(data.tickets.find((t) => t.code === selected.code));
    else $("#detail").close();
    toast(
      a === "message"
        ? "Ответ передан в чат или поставлен в очередь"
        : "Сохранено",
    );
  } catch (e) {
    alert(
      {
        kitchen: "Сначала проверьте состав на кухне и ответьте на обращение по заказу.",
        budget: "Сумма выше бюджета клиента.",
        expired: "Желаемое время уже прошло. Свяжитесь с клиентом.",
        outside_window: "Закрылось окно WhatsApp. Дождитесь нового сообщения.",
        refresh: "Данные изменились. Обновите список.",
        message: "Проверьте сообщение.",
        fee: "Уточните тариф.",
        link: "Нужна HTTPS-ссылка на разрешённый домен.",
        inventory: "Цена или наличие изменились. Свяжитесь с клиентом.",
      }[e.message] || "Не удалось сохранить. Проверьте данные и авторизацию.",
    );
  }
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.tab) {
    tab = b.dataset.tab;
    draw();
  }
  if (b.dataset.key) detail(data.tickets.find((t) => t.code === b.dataset.key));
  if (b.dataset.act) run(b.dataset.act);
});
async function refresh() {
  try {
    data = await api("/api/operator");
    nav(true);
    draw();
  } catch (e) {
    if (e.status === 401) {
      $("#detail").close();
      nav(false);
    } else toast("Не удалось обновить список");
  }
}
$("#loginlogo").innerHTML = art("chef");
$("#login").onsubmit = async (e) => {
  e.preventDefault();
  try {
    await api("/api/login", { password: $("#password").value });
    $("#password").value = "";
    await refresh();
  } catch (e) {
    $("#hint").textContent =
      e.status === 503
        ? "Задайте пароль командой python -m app.password и перезапустите сервер."
        : e.status === 429
          ? "Слишком много попыток. Подождите минуту."
          : "Проверьте пароль.";
  }
};
$("#sync").onclick = refresh;
nav(false);
refresh();
setInterval(() => {
  if (!document.hidden && !$("#detail").open && !$("#desk").hidden) refresh();
}, 10000);

let stockID;
$("#sku").oninput = () => { $("#editStock").hidden=true; stockID=null; };
$("#lookup").onsubmit = async (event) => {
  event.preventDefault();
  const id = $("#sku").value.trim().toUpperCase();
  $("#editStock").hidden=true;
  try {
    if (!/^MK[0-9]{3,6}$/.test(id)) throw Error();
    const row = await api("/api/operator/stock/"+id);
    if ($("#sku").value.trim().toUpperCase()!==row.id) return;
    stockID=row.id;
    $("#stockTitle").textContent = row.id+" · "+row.name+" · "+row.restaurant;
    $("#cost").value=row.price;
    $("#listed").checked=row.available;
    $("#editStock").hidden=false;
  } catch { $("#stockTitle").textContent="Проверьте ID и доступ."; }
};
$("#editStock").onsubmit = async (event) => {
  event.preventDefault();
  if (!stockID || !confirm("Изменить меню для всех гостей · "+stockID+"?")) return;
  try {
    await api("/api/operator/stock",{items:[{id:stockID,price:Number($("#cost").value),available:$("#listed").checked}]});
    toast("Меню обновлено");
    $("#editStock").hidden=true;
  } catch { toast("Не удалось сохранить. Проверьте цену и доступ."); }
};
