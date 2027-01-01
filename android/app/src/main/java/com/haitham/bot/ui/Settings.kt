package com.haitham.bot.ui

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.haitham.bot.AlertService
import com.haitham.bot.ApiError
import com.haitham.bot.Hub
import com.haitham.bot.Ui
import com.haitham.bot.arr
import com.haitham.bot.json
import com.haitham.bot.num
import com.haitham.bot.obj
import com.haitham.bot.objects
import com.haitham.bot.str
import com.haitham.bot.strings
import org.json.JSONArray
import org.json.JSONObject

@Composable
fun SettingsScreen(ui: Ui, start: String = "") {
    var page by rememberSaveable { mutableStateOf(start) }
    if (page.isNotEmpty()) BackHandler { page = "" }
    val s = ui.settings!!
    when (page) {
        "style" -> Page(t("أسلوب التداول", "Trading style"), { page = "" }) { StylePage(ui) }
        "engine" -> Page(t("التشغيل على الجوال", "Running on this phone"), { page = "" }) { EnginePage() }
        "mode" -> Page(t("وضع التشغيل", "Trading mode"), { page = "" }) { ModePage(ui) }
        "broker" -> Page(t("حساب التداول", "Trading account"), { page = "" }) { BrokerPage(ui) }
        "symbols" -> SymbolsPage(ui) { page = "" }
        "strategies" -> Page(t("الاستراتيجيات", "Strategies"), { page = "" }) { StrategiesPage(ui) }
        "risk" -> Page(t("إدارة المخاطر", "Risk limits"), { page = "" }) { RiskPage(ui) }
        "manage" -> Page(t("إدارة الصفقة", "Trade management"), { page = "" }) { ManagePage(ui) }
        "paper" -> Page(t("الحساب التجريبي", "Paper account"), { page = "" }) { PaperPage(ui) }
        "alerts" -> Page(t("الإشعارات", "Notifications"), { page = "" }) { AlertsPage(ui) }
        "security" -> Page(t("الأمان والأجهزة", "Security and devices"), { page = "" }) { SecurityPage(ui) }
        "log" -> LogPage(ui) { page = "" }
        else -> Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), Arrangement.spacedBy(14.dp)) {
            Title(t("الإعدادات", "Settings"))
            val b = ui.state!!.obj("broker")
            val fast = s.str("style") == "fast"
            Panel {
                Nav(t("أسلوب التداول", "Trading style"), if (fast) t("سريع", "Fast") else t("شموع", "Candles")) { page = "style" }
                if (ui.local) Nav(t("التشغيل على الجوال", "Running on this phone"), "") { page = "engine" }
                Nav(t("وضع التشغيل", "Trading mode"), modeName(s.str("mode"))) { page = "mode" }
                Nav(t("حساب التداول", "Trading account"), b.str("label").ifBlank { t("غير مربوط", "Not connected") }) { page = "broker" }
                Nav(t("الأصول والإطار الزمني", "Instruments and timeframe"), ltr("${ui.symbols().size} · ${s.str("timeframe")}")) { page = "symbols" }
                val on = s.obj("strategies").let { o -> o.keys().asSequence().count { o.obj(it).optBoolean("enabled") } }
                if (!fast) Nav(t("الاستراتيجيات", "Strategies"), "$on") { page = "strategies" }
            }
            Panel {
                Nav(t("إدارة المخاطر", "Risk limits"), ltr("${plain(s.obj("risk").num("risk_pct"))}%")) { page = "risk" }
                if (!fast) Nav(t("إدارة الصفقة", "Trade management"), "") { page = "manage" }
                Nav(t("الحساب التجريبي", "Paper account"), "") { page = "paper" }
            }
            Panel {
                Nav(t("الإشعارات", "Notifications"), if (Hub.vault.alerts) t("تعمل", "On") else t("متوقفة", "Off")) { page = "alerts" }
                Nav(t("الأمان والأجهزة", "Security and devices"), "") { page = "security" }
                Nav(t("سجل الأحداث", "Event log"), "") { page = "log" }
                Nav(t("اللغة", "Language"), if (ui.arabic) "English" else "العربية") { Hub.setArabic(!ui.arabic) }
            }
            Note(t("التداول قد يؤدي إلى خسارة رأس المال كله. البوت ينفذ قواعد محددة ولا يضمن أي ربح.", "Trading can lose all your capital. The bot follows fixed rules and guarantees no profit."))
        }
    }
}

@Composable
private fun Nav(name: String, value: String, onClick: () -> Unit) =
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(onClick = onClick), Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
        Text(name, Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge, color = C.text)
        Text(value, style = MaterialTheme.typography.labelMedium, color = C.gold, maxLines = 1)
        Icon(Icons.AutoMirrored.Rounded.KeyboardArrowRight, null, tint = C.dim)
    }

@Composable
private fun Page(title: String, back: () -> Unit, body: @Composable ColumnScope.() -> Unit) =
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), Arrangement.spacedBy(14.dp)) {
        PageHead(title, back)
        body()
    }

@Composable
private fun PageHead(title: String, back: () -> Unit) = Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween, Alignment.CenterVertically) {
    Text(title, style = MaterialTheme.typography.titleLarge, color = C.text); TextButton(back) { Text(t("رجوع", "Back")) }
}

// ---- style: fast or candles --------------------------------------------------------------------
@Composable
private fun StylePage(ui: Ui) {
    val s = ui.settings!!; val f = s.obj("fast"); val lim = ui.schema!!.obj("limits").obj("fast"); val fast = s.str("style") == "fast"
    Chips(listOf("fast", "candles"), { it == s.str("style") }, { if (it == "fast") t("سكالبينج سريع", "Fast scalping") else t("شموع مغلقة", "Closed candles") }) { Hub.save(json("style" to it)) }
    Note(if (fast) t("يدخل عند حركة سريعة غير معتادة، ويفتح عدة صفقات صغيرة بلوت تحدده أنت، ويغلقها بالهدف أو الوقف أو انتهاء الوقت.", "Enters on an unusually fast move, opens several small trades with your lot, and closes them by target, stop or time.") else t("يحلل الشموع المغلقة ويحسب الحجم تلقائيًا من نسبة المخاطرة.", "Analyses closed candles and sizes trades from your risk percentage."))
    if (!fast) return
    fun save(vararg p: Pair<String, Any?>) = Hub.save(json("fast" to json(*p)))
    @Composable fun n(k: String, name: String, unit: String = "") = NumberRow(name, f.num(k), unit, range(lim.optJSONArray(k))) { save(k to it) }
    val presets = ui.schema.obj("fast_presets")
    fun isOn(p: JSONObject) = p.keys().asSequence().all { k -> if (k == "follow") p.optBoolean(k) == f.optBoolean(k) else kotlin.math.abs((p.num(k) ?: 0.0) - (f.num(k) ?: -1.0)) < 1e-9 }
    Panel {
        Title(t("إعداد جاهز", "Preset"))
        Chips(listOf("video", "tested"), { isOn(presets.obj(it)) }, { if (it == "video") t("مثل الفيديو", "Like the video") else t("أبطأ وأهدافه أكبر", "Slower, larger targets") }) { Hub.save(json("fast" to presets.obj(it))) }
        if (isOn(presets.obj("video"))) Note(t("خسر هذا الإعداد في اختبارنا على 40 يومًا من الأسعار الحقيقية، لأن السبريد أكبر من هدف الصفقة غالبًا.", "This preset lost in our test on 40 days of real prices, because the spread is often larger than the target."), C.down)
        else if (isOn(presets.obj("tested"))) Note(t("أفضل ما وجدناه على الذهب، ونتيجته غير مستقرة. على البيتكوين خسر أغلب ما جربناه.", "The best we found on gold, with unstable results. On bitcoin most settings lost."), C.gold)
    }
    Panel {
        n("lot", t("اللوت", "Lot"), t("لوت", "lot")); n("max_positions", t("أقصى عدد صفقات معًا", "Trades at the same time"))
        n("target_pct", t("هدف الصفقة من السعر", "Target, % of price"), "%"); n("stop_pct", t("وقف الصفقة من السعر", "Stop, % of price"), "%")
        ui.symbols().forEach { sym ->
            val unit = when { sym.startsWith("XAU") || sym.startsWith("GOLD") -> 100.0; sym.startsWith("BTC") || sym.startsWith("ETH") -> 1.0; else -> null }
            val px = ui.state!!.obj("prices").optJSONObject(sym)?.num("bid")
            if (unit != null && px != null && ui.symbolsKey() == "binance") {
                val k = px * unit * (f.num("lot") ?: 0.0) / 100
                Pair2("$sym · ${t("هدف / وقف", "target / stop")}", money(k * (f.num("target_pct") ?: 0.0), sign = true) + "  /  " + money(-k * (f.num("stop_pct") ?: 0.0)))
            }
        }
    }
    Panel {
        Title(t("الجلسة", "Session"), t("تبدأ عند الضغط على START. يتوقف البوت وحده عند بلوغ أحدهما.", "Starts when you press START. The bot stops by itself at either one."))
        n("session_loss", t("أقصى خسارة للجلسة", "Maximum session loss"), "USD"); n("session_target", t("هدف ربح الجلسة (0 = بلا)", "Session profit target (0 = none)"), "USD")
    }
    Panel {
        Title(t("شرط الدخول", "Entry rule"))
        n("window_s", t("يقيس الحركة خلال", "Measures the move over"), t("ثانية", "s")); n("power", t("قوة الحركة المطلوبة", "Required strength"), "×")
        n("gap_s", t("أقل فاصل بين صفقتين", "Minimum gap between trades"), t("ثانية", "s")); n("hold_s", t("أقصى مدة للصفقة", "Maximum trade time"), t("ثانية", "s"))
        Toggle(t("الدخول مع اتجاه الحركة", "Trade with the move"), t("عند الإيقاف يدخل عكسها", "When off, trades against it"), f.optBoolean("follow"), !ui.busy) { save("follow" to it) }
    }
}

@SuppressLint("BatteryLife")
@Composable
private fun EnginePage() {
    val ctx = LocalContext.current
    val pm = ctx.getSystemService(PowerManager::class.java)
    var free by remember { mutableStateOf(pm.isIgnoringBatteryOptimizations(ctx.packageName)) }
    LaunchedEffect(Unit) { while (true) { free = pm.isIgnoringBatteryOptimizations(ctx.packageName); kotlinx.coroutines.delay(1500) } }
    Panel {
        Pair2(t("العمل في الخلفية", "Background work"), if (free) t("مسموح", "Allowed") else t("مقيد", "Restricted"), if (free) C.up else C.down)
        if (!free) Big(t("السماح بالعمل الدائم", "Allow non-stop running"), Modifier.fillMaxWidth()) {
            runCatching { ctx.startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + ctx.packageName))) }
        }
        Note(t("أبقِ الجوال مشحونًا ومتصلًا. يمكنك إغلاق الشاشة. لا تستخدم «إيقاف إجباري» للتطبيق.", "Keep the phone charged and online. The screen can be off. Do not force-stop the app."))
        Note(t("في شاومي وهواوي وأوبو فعّل أيضًا «التشغيل التلقائي» للتطبيق من إعدادات الجوال.", "On Xiaomi, Huawei and Oppo also enable Autostart for the app in the phone's settings."))
    }
    Panel {
        Title(t("لو انقطع الإنترنت أو انطفأ الجوال", "If the internet or the phone goes off"))
        Note(t("الصفقات الحقيقية تبقى محمية بوقف الخسارة والهدف عند الوسيط. لا تُفتح صفقات جديدة، ولا يعمل الإغلاق بالوقت أو حد الجلسة حتى يعود الجوال.", "Real trades keep their stop and target at the broker. No new trades open, and time and session limits pause until the phone is back."))
    }
}

// ---- mode ----------------------------------------------------------------------------------------
@Composable
private fun ModePage(ui: Ui) {
    val cur = ui.settings!!.str("mode")
    var gate by remember { mutableStateOf<JSONObject?>(null) }
    var want by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(ui.revision) { runCatching { gate = Hub.get("/api/live-gate") as JSONObject } }
    listOf(
        Triple("paper", modeName("paper"), t("أسعار حقيقية وأموال وهمية.", "Live prices, simulated money.")),
        Triple("semi", modeName("semi"), t("تصلك الإشارة وتنفذ على حسابك بعد موافقتك.", "You approve each signal before it trades your account.")),
        Triple("auto", modeName("auto"), t("ينفذ البوت على حسابك ضمن حدود المخاطر.", "The bot trades your account within your risk limits.")),
    ).forEach { (id, name, d) ->
        Panel {
            Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(10.dp), Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) { Title(name, d) }
                if (id == cur) Tag(t("الحالي", "Current"), C.gold)
                else Big(t("اختيار", "Choose"), color = C.raised, enabled = !ui.busy) { if (id == "paper" || cur != "paper") Hub.act("POST", "/api/mode", json("mode" to id)) else want = id }
            }
        }
    }
    gate?.let { g ->
        Panel {
            Title(t("شروط التداول على حسابك", "Conditions for trading your account"), if (g.optBoolean("real")) t("هذا حساب حقيقي أو لم يُعرف نوعه.", "This account is real, or its type is unknown.") else t("حساب الوسيط تجريبي.", "This is a broker demo account."))
            g.arr("checks").forEach { c ->
                Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(10.dp), Alignment.CenterVertically) { Dot(if (c.optBoolean("ok")) C.up else C.down); Text(c.loc(), style = MaterialTheme.typography.bodyMedium, color = C.text) }
            }
        }
    }
    want?.let { m ->
        var word by remember { mutableStateOf("") }
        val real = gate?.optBoolean("real") != false
        AlertDialog(
            { want = null }, { TextButton({ want = null; Hub.act("POST", "/api/mode", json("mode" to m, "confirm" to word), t("تم التبديل. اضغط START للبدء", "Switched. Press START to begin")) }, enabled = word.isNotBlank()) { Text(t("تأكيد", "Confirm"), color = if (real) C.down else C.gold) } },
            dismissButton = { TextButton({ want = null }) { Text(t("إلغاء", "Cancel"), color = C.dim) } }, containerColor = C.card,
            title = { Text(if (real) t("تداول بأموال حقيقية", "Trade with real money") else t("تداول على حساب الوسيط التجريبي", "Trade the broker demo")) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    if (real) Note(t("قد تخسر كل رصيد الحساب. نتائج الاختبار لا تضمن المستقبل.", "You can lose the whole account balance. Test results do not guarantee the future."))
                    Field(word, t("اكتب: أوافق", "Type: CONFIRM"), ltrText = false) { word = it }
                }
            },
        )
    }
}

// ---- broker --------------------------------------------------------------------------------------
@Composable
private fun BrokerPage(ui: Ui) {
    val b = ui.state!!.obj("broker"); val st = b.str("state")
    var del by remember { mutableStateOf(false) }
    if (st != "none") Panel {
        Title(b.str("label").ifBlank { "—" }, b.str("account"))
        Pair2(t("الحالة", "Status"), when (st) { "connected" -> t("متصل", "Connected"); "connecting" -> t("جارٍ الاتصال، قد يستغرق دقائق", "Connecting, may take minutes"); else -> t("غير متصل", "Offline") }, if (st == "connected") C.up else if (st == "connecting") C.gold else C.down)
        if (st == "connected") Pair2(t("نوع الحساب", "Account type"), when (b.opt("demo")) { true -> t("تجريبي", "Demo"); false -> t("حقيقي", "Real"); else -> t("غير معروف، يُعامل كحقيقي", "Unknown, treated as real") })
        b.obj("error").loc().takeIf { it.isNotBlank() }?.let { Note(it, C.down) }
        if (st == "connected" && ui.settings!!.str("mode") == "paper") Toggle(t("التداول التجريبي بأسعار وسيطك", "Paper trade with your broker's prices"), on = ui.settings.str("paper_feed") == "broker") { Hub.save(json("paper_feed" to if (it) "broker" else "binance")) }
        Big(t("فصل الحساب وحذف بياناته", "Disconnect and delete credentials"), Modifier.fillMaxWidth(), C.raised) { del = true }
    }
    if (del) Ask(t("فصل الحساب؟", "Disconnect?"), t("تُحذف بيانات الربط من البوت.", "The credentials are deleted from the bot."), t("فصل", "Disconnect"), C.down, { del = false }) { Hub.act("DELETE", "/api/broker", ok = t("تم الفصل", "Disconnected")) }

    var type by rememberSaveable { mutableStateOf("metatrader") }
    val f = remember { androidx.compose.runtime.mutableStateMapOf<String, String>() }
    @Composable fun fld(k: String, label: String, secret: Boolean = false, lines: Int = 1) = Field(f[k] ?: "", label, secret, lines = lines) { f[k] = it }
    Panel {
        Title(if (st == "none") t("ربط حساب", "Connect an account") else t("ربط حساب آخر بدلًا منه", "Connect a different account"))
        Chips(listOf("metatrader", "exness"), { it == type }, { if (it == "exness") t("Exness مباشر", "Exness direct") else t("أي وسيط MT4/MT5", "Any MT4/MT5 broker") }) { type = it }
        if (type == "metatrader") {
            Note(t("الربط عبر خدمة MetaApi السحابية، بلا تثبيت MetaTrader. الخدمة قد تكون مدفوعة حسب خطتهم.", "Connects through the MetaApi cloud service; no MetaTrader to install. Their plan may be paid."))
            val brokers = ui.schema!!.arr("brokers")
            var id by rememberSaveable { mutableStateOf("") }
            Chips(brokers, { it.str("id") == id }, { if (it.str("id") == "other") t("وسيط آخر", "Other") else it.str("name") }) { id = it.str("id") }
            var ver by rememberSaveable { mutableStateOf("mt5") }
            Chips(listOf("mt5", "mt4"), { it == ver }, { it.uppercase() }) { ver = it }
            fld("login", t("رقم الحساب", "Account number")); fld("password", t("كلمة مرور التداول", "Trading password"), true)
            fld("server", t("اسم السيرفر كما في رسالة الوسيط", "Server name from the broker's email"))
            fld("token", t("رمز MetaApi (API token)", "MetaApi token"), lines = 2)
            val ok = listOf("login", "password", "server", "token").all { !f[it].isNullOrBlank() } && id.isNotBlank()
            Big(if (ui.busy) t("جارٍ التحقق من الوسيط…", "Checking with the broker…") else t("ربط الحساب", "Connect"), Modifier.fillMaxWidth(), enabled = ok && !ui.busy) {
                val name = brokers.first { it.str("id") == id }.str("name").takeIf { id != "other" } ?: f["server"]!!.substringBefore('-')
                Hub.act("PUT", "/api/broker", json("type" to "metatrader", "label" to name, "platform" to ver, "login" to ascii(f["login"]!!), "password" to f["password"], "server" to f["server"]!!.trim(), "token" to f["token"]!!.filterNot { it.isWhitespace() }), t("قُبلت البيانات، جارٍ الاتصال", "Accepted, connecting")) { f.clear() }
            }
            Note(t("كلمة مرور الحساب تُرسل إلى MetaApi ولا تُخزن هنا.", "The account password goes to MetaApi and is not stored here."))
        } else {
            Note(t("من المنطقة الشخصية: API Management ثم أنشئ مفتاحًا بصلاحية Trading فقط. لا تفعّل Transfers.", "In your Personal Area open API Management and create a key with the Trading scope only. Never enable Transfers."))
            fld("account_id", t("رقم حساب التداول", "Trading account number")); fld("gateway", t("العنوان من DNS Hostnames", "Host from DNS Hostnames"))
            fld("api_key", "API Key"); fld("private_key", t("المفتاح الخاص", "Private key"), lines = 3)
            val ok = listOf("account_id", "gateway", "api_key", "private_key").all { !f[it].isNullOrBlank() }
            Big(t("ربط الحساب", "Connect"), Modifier.fillMaxWidth(), enabled = ok && !ui.busy) {
                Hub.act("PUT", "/api/broker", json("type" to "exness", "label" to "Exness", "account_id" to ascii(f["account_id"]!!), "gateway" to f["gateway"]!!.trim(), "api_key" to f["api_key"]!!.trim(), "private_key" to f["private_key"]!!.trim()), t("حُفظت البيانات مشفرة، جارٍ الاتصال", "Saved encrypted, connecting")) { f.clear() }
            }
        }
    }
}

// ---- instruments ---------------------------------------------------------------------------------
@Composable
private fun SymbolsPage(ui: Ui, back: () -> Unit) {
    val key = ui.symbolsKey()
    val chosen = ui.symbols()
    var all by remember { mutableStateOf<List<JSONObject>>(emptyList()) }
    var err by remember { mutableStateOf("") }
    var q by rememberSaveable { mutableStateOf("") }
    var cat by rememberSaveable { mutableStateOf("") }
    LaunchedEffect(key) { try { all = (Hub.get("/api/instruments?source=$key") as JSONArray).objects() } catch (e: ApiError) { err = if (Hub.ar) e.ar else e.en } }
    val cats = mapOf("" to t("الكل", "All"), "metals" to t("معادن", "Metals"), "crypto" to t("رقمية", "Crypto"), "forex" to t("عملات", "Forex"), "indices" to t("مؤشرات", "Indices"), "energy" to t("طاقة", "Energy"), "other" to t("أخرى", "Other"))
    val rows = all.filter { (cat.isEmpty() || it.str("category") == cat) && (q.isBlank() || it.str("symbol").contains(q.trim(), true) || it.str("name").contains(q.trim(), true)) }.sortedByDescending { it.str("symbol") in chosen }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item { PageHead(t("الأصول والإطار الزمني", "Instruments and timeframe"), back) }
        item {
            Panel {
                Title(t("الإطار الزمني", "Timeframe"), t("الأطر الأصغر صفقاتها أكثر وتكلفتها أعلى.", "Smaller timeframes trade more and cost more."))
                Chips(ui.schema!!.optJSONArray("timeframes").strings(), { it == ui.settings!!.str("timeframe") }, { it }) { Hub.save(json("timeframe" to it)) }
            }
        }
        if (all.size > 12) item { Field(q, t("بحث", "Search")) { q = it } }
        item { Chips(cats.keys.filter { c -> c.isEmpty() || all.any { it.str("category") == c } }, { it == cat }, { cats[it]!! }) { cat = it } }
        if (err.isNotBlank()) item { Note(err, C.down) }
        items(rows.take(300), { it.str("symbol") }) { i ->
            val s = i.str("symbol"); val on = s in chosen
            fun flip() { if (!ui.busy) Hub.save(json("symbols" to json(key to JSONArray(if (on) chosen - s else chosen + s)))) }
            Row(Modifier.fillMaxWidth().heightIn(min = 52.dp).clickable { flip() }, Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
                Checkbox(on, { flip() }, colors = CheckboxDefaults.colors(checkedColor = C.gold, checkmarkColor = C.ink))
                Column(Modifier.weight(1f)) { Text(s, style = MaterialTheme.typography.labelLarge, color = C.text); Text(i.str("name"), style = MaterialTheme.typography.bodySmall, color = C.dim, maxLines = 1) }
            }
        }
    }
}

// ---- strategies, risk, management ----------------------------------------------------------------
@Composable
private fun StrategiesPage(ui: Ui) {
    val cfg = ui.settings!!.obj("strategies"); val info = ui.schema!!.obj("strategies"); val lim = ui.schema.obj("param_limits")
    cfg.keys().asSequence().toList().forEach { id ->
        val c = cfg.obj(id); val p = c.obj("params")
        Panel {
            Toggle(info.obj(id).loc(), info.obj(id).loc("desc_"), c.optBoolean("enabled"), !ui.busy) { Hub.save(json("strategies" to json(id to json("enabled" to it)))) }
            if (c.optBoolean("enabled")) p.keys().asSequence().toList().forEach { k ->
                val name = when (k) { "sl_atr" -> t("مسافة الوقف (× ATR)", "Stop distance (x ATR)"); "rr" -> t("الهدف إلى الوقف", "Target to stop"); "adx_min" -> t("أقل قوة اتجاه ADX", "Minimum ADX"); "lookback" -> t("عدد شموع النطاق", "Range candles"); else -> t("حد تشبع RSI", "RSI extreme") }
                NumberRow(name, p.num(k), range = range(lim.optJSONArray(k))) { v -> Hub.save(json("strategies" to json(id to json("params" to json(k to v))))) }
            }
        }
    }
    Note(t("بعد تغيير أي قيمة أعد الاختبار من المختبر.", "After changing a value, test again in the Lab."))
}

private fun range(a: JSONArray?) = a?.let { ltr("${plain(it.optDouble(0))} – ${plain(it.optDouble(1))}") }

@Composable
private fun RiskPage(ui: Ui) {
    val r = ui.settings!!.obj("risk"); val lim = ui.schema!!.obj("limits").obj("risk")
    @Composable fun n(k: String, name: String, unit: String = "") = NumberRow(name, r.num(k), unit, range(lim.optJSONArray(k))) { Hub.save(json("risk" to json(k to it))) }
    @Composable fun b(k: String, name: String, note: String? = null) = Toggle(name, note, r.optBoolean(k), !ui.busy) { Hub.save(json("risk" to json(k to it))) }
    Panel {
        Title(t("حجم المخاطرة", "Risk size"))
        n("risk_pct", t("المخاطرة لكل صفقة", "Risk per trade"), "%"); n("max_total_risk_pct", t("مجموع المخاطرة المفتوحة", "Total open risk"), "%")
        n("max_leverage", t("أقصى رافعة فعلية", "Maximum effective leverage"), "×"); n("max_lot", t("أكبر حجم صفقة", "Largest trade size"), t("لوت", "lot"))
    }
    Panel {
        Title(t("حدود الخسارة", "Loss limits"), t("يتوقف التداول تلقائيًا عند بلوغها.", "Trading stops automatically when reached."))
        n("max_daily_loss_pct", t("الخسارة اليومية", "Daily loss"), "%"); n("max_weekly_loss_pct", t("الخسارة الأسبوعية", "Weekly loss"), "%")
        n("max_consecutive_losses", t("خسائر متتالية قبل الاستراحة", "Losses in a row before a pause")); n("cooldown_minutes", t("مدة الاستراحة", "Pause length"), t("دقيقة", "min"))
        n("session_target", t("هدف ربح يومي (0 = بلا)", "Daily profit target (0 = none)"))
        b("close_on_limit", t("إغلاق الصفقات عند بلوغ الحد", "Close trades when a limit is hit"))
    }
    Panel {
        Title(t("شروط الدخول", "Entry rules"))
        n("min_strength", t("أقل قوة إشارة", "Minimum signal strength"), "%"); n("max_open", t("أقصى صفقات مفتوحة", "Maximum open trades")); n("max_per_symbol", t("أقصى صفقات لكل أصل", "Maximum per instrument"))
        n("max_spread_pct_of_stop", t("أقصى سبريد من مسافة الوقف", "Maximum spread vs stop distance"), "%")
        b("allow_buy", t("السماح بالشراء", "Allow buys")); b("allow_sell", t("السماح بالبيع", "Allow sells"))
        b("intraday_close", t("إغلاق الصفقات بنهاية اليوم", "Close trades at day end"), t("للتداول اليومي دون تبييت", "Day trading, nothing held overnight"))
    }
    Panel {
        val ok = ui.state!!.obj("news").optBoolean("ok")
        b("news_filter", t("تجنب الأخبار القوية", "Avoid high-impact news"), if (r.optBoolean("news_filter") && !ok) t("تقويم الأخبار غير متاح الآن، فالفلتر لا يعمل", "Calendar unavailable, the filter is not working") else null)
        n("news_before_min", t("قبل الخبر", "Before news"), t("دقيقة", "min")); n("news_after_min", t("بعد الخبر", "After news"), t("دقيقة", "min"))
    }
}

@Composable
private fun ManagePage(ui: Ui) {
    val m = ui.settings!!.obj("manage"); val lim = ui.schema!!.obj("limits").obj("manage")
    @Composable fun n(k: String, name: String, unit: String = "R") = NumberRow(name, m.num(k), unit, range(lim.optJSONArray(k))) { Hub.save(json("manage" to json(k to it))) }
    @Composable fun b(k: String, name: String) = Toggle(name, null, m.optBoolean(k), !ui.busy) { Hub.save(json("manage" to json(k to it))) }
    Note(t("R تعني مسافة وقف الخسارة الأصلية. 1R ربح يساوي المبلغ الذي خاطرت به.", "R is the original stop distance. A 1R gain equals the amount you risked."))
    Panel { b("breakeven", t("نقل الوقف إلى التعادل", "Move stop to break-even")); n("breakeven_r", t("عند ربح", "At a gain of")) }
    Panel { b("partial", t("إغلاق جزئي", "Partial close")); n("partial_r", t("عند ربح", "At a gain of")); n("partial_pct", t("نسبة الإغلاق", "Close portion"), "%") }
    Panel { b("trailing", t("وقف متحرك", "Trailing stop")); n("trail_start_r", t("يبدأ عند ربح", "Starts at a gain of")); n("trail_atr", t("المسافة خلف السعر", "Distance behind price"), "× ATR") }
}

@Composable
private fun PaperPage(ui: Ui) {
    val p = ui.settings!!.obj("paper")
    var ask by remember { mutableStateOf<Double?>(null) }
    Panel {
        NumberRow(t("رصيد البداية", "Starting balance"), p.num("start_balance"), "USD") { ask = it }
        NumberRow(t("سبريد البيتكوين", "Bitcoin spread"), p.num("btc_spread"), "USD") { Hub.save(json("paper" to json("btc_spread" to it))) }
        NumberRow(t("سبريد الذهب", "Gold spread"), p.num("gold_spread"), "USD") { Hub.save(json("paper" to json("gold_spread" to it))) }
        Note(t("اكتب السبريد الفعلي عند وسيطك لتكون التجربة صادقة.", "Enter your broker's real spread to keep the trial honest."))
        NumberRow(t("الانزلاق السعري المفترض", "Assumed slippage"), p.num("slippage_pct"), "%") { Hub.save(json("paper" to json("slippage_pct" to it))) }
        Big(t("بدء حساب تجريبي جديد", "Start a new paper account"), Modifier.fillMaxWidth(), C.raised) { ask = p.num("start_balance") }
    }
    ask?.let { v -> Ask(t("حساب تجريبي جديد؟", "New paper account?"), t("يبدأ الرصيد من ", "Balance restarts at ") + money(v, "USD") + t(" وتُلغى الصفقات التجريبية المفتوحة. سجل الصفقات المغلقة يبقى.", ". Open paper trades are discarded; closed history stays."), t("بدء", "Start"), onNo = { ask = null }) { Hub.act("POST", "/api/paper/reset", json("balance" to v), t("بدأ حساب جديد", "New account started")) } }
}

// ---- alerts, security, log -----------------------------------------------------------------------
@SuppressLint("BatteryLife")
@Composable
private fun AlertsPage(ui: Ui) {
    val ctx = LocalContext.current
    var on by remember { mutableStateOf(Hub.vault.alerts) }
    fun enable() {
        Hub.vault.alerts = true; on = true; AlertService.start(ctx)
        val pm = ctx.getSystemService(PowerManager::class.java)
        if (!pm.isIgnoringBatteryOptimizations(ctx.packageName)) runCatching { ctx.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
    }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) enable() else runCatching { ctx.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", ctx.packageName, null))) }
    }
    val n = ui.settings!!.obj("notify")
    Panel {
        Toggle(t("تشغيل الإشعارات", "Enable notifications"), t("يبقى التطبيق متصلًا بالسيرفر في الخلفية. اسمح له بالعمل دون قيود البطارية.", "Keeps a background link to your server. Allow it to run without battery limits."), on) {
            if (!it) { Hub.vault.alerts = false; on = false; if (!ui.local) AlertService.stop(ctx) } else if (Build.VERSION.SDK_INT >= 33) ask.launch(Manifest.permission.POST_NOTIFICATIONS) else enable()
        }
    }
    if (on) Panel {
        listOf("open" to t("فتح صفقة", "Trade opened"), "close" to t("إغلاق صفقة ونتيجتها", "Trade closed with result"), "signal" to t("إشارات واقتراحات", "Signals and suggestions"), "risk" to t("حدود المخاطر وتوقف البوت", "Risk limits and bot stop"), "connection" to t("انقطاع الاتصال وعودته", "Connection lost or restored"), "error" to t("أخطاء التنفيذ", "Execution errors")).forEach { (k, name) ->
            Toggle(name, null, n.optBoolean(k, true), !ui.busy) { Hub.save(json("notify" to json(k to it))) }
        }
    }
}

@Composable
private fun SecurityPage(ui: Ui) {
    var lock by remember { mutableStateOf(Hub.vault.lock) }
    var devs by remember { mutableStateOf<List<JSONObject>>(emptyList()) }
    var bye by remember { mutableStateOf(false) }
    LaunchedEffect(ui.revision) { runCatching { devs = (Hub.get("/api/devices") as JSONArray).objects() } }
    Panel { Toggle(t("قفل التطبيق بالبصمة أو رمز الجوال", "Lock with fingerprint or phone PIN"), null, lock) { lock = it; Hub.vault.lock = it } }
    Panel {
        Title(t("الأجهزة المربوطة", "Paired devices"))
        devs.forEach { d ->
            Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) { Text(d.str("name"), style = MaterialTheme.typography.labelLarge, color = C.text); Text(t("آخر اتصال ", "Last seen ") + time(d.num("last_seen")), style = MaterialTheme.typography.bodySmall, color = C.dim) }
                if (d.optBoolean("me")) Tag(t("هذا الجوال", "This phone"), C.gold) else TextButton({ Hub.act("DELETE", "/api/devices/${d.optLong("id")}") }) { Text(t("إلغاء الربط", "Remove"), color = C.down) }
            }
        }
    }
    Big(if (ui.local) t("إيقاف المحرك على هذا الجوال", "Stop running on this phone") else t("إلغاء ربط هذا الجوال", "Unpair this phone"), Modifier.fillMaxWidth(), C.raised) { bye = true }
    if (bye) Ask(if (ui.local) t("إيقاف المحرك؟", "Stop the engine?") else t("إلغاء الربط؟", "Unpair?"), if (ui.local) t("يتوقف التداول على هذا الجوال. السجل والإعدادات تبقى محفوظة.", "Trading on this phone stops. History and settings are kept.") else t("يواصل البوت عمله على السيرفر. تحتاج رمز ربط جديد للعودة.", "The bot keeps running on the server. You need a new pairing code to return."), if (ui.local) t("إيقاف", "Stop") else t("إلغاء الربط", "Unpair"), C.down, { bye = false }) {
        val me = devs.firstOrNull { it.optBoolean("me") }?.optLong("id")
        if (me == null || ui.local) Hub.forget() else Hub.act("DELETE", "/api/devices/$me") { Hub.forget() }
    }
}

@Composable
private fun LogPage(ui: Ui, back: () -> Unit) {
    var rows by remember { mutableStateOf(ui.events) }
    LaunchedEffect(ui.revision) { runCatching { rows = (Hub.get("/api/events?limit=200") as JSONArray).objects() } }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item { PageHead(t("سجل الأحداث", "Event log"), back) }
        items(rows, { it.optLong("id") }) { e ->
            Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(10.dp)) {
                Column(Modifier.padding(top = 9.dp)) { Dot(when (e.str("level")) { "error", "loss" -> C.down; "risk", "warn" -> C.gold; else -> C.up }) }
                Column(Modifier.weight(1f)) {
                    Text(e.loc(), style = MaterialTheme.typography.bodyLarge, color = C.text)
                    e.loc("body_").takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = C.dim) }
                    Text(time(e.num("ts")), style = MaterialTheme.typography.bodySmall, color = C.dim)
                }
            }
        }
    }
}
