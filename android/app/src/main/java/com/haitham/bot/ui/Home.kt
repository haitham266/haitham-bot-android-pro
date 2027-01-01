package com.haitham.bot.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.AlertDialog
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import com.haitham.bot.ApiError
import com.haitham.bot.Hub
import com.haitham.bot.Link
import com.haitham.bot.Ui
import com.haitham.bot.arr
import com.haitham.bot.json
import com.haitham.bot.num
import com.haitham.bot.obj
import com.haitham.bot.str
import com.haitham.bot.strings
import kotlinx.coroutines.delay
import org.json.JSONObject

fun modeName(m: String) = when (m) { "paper" -> t("تجريبي", "Paper"); "semi" -> t("شبه آلي", "Semi-auto"); else -> t("آلي كامل", "Full auto") }
fun sideName(s: String) = if (s == "buy") t("شراء", "Buy") else t("بيع", "Sell")
fun sideColor(s: String) = if (s == "buy") C.up else C.down
fun Ui.strategy(id: String): String = if (id == "fast") t("سكالبينج سريع", "Fast scalping") else schema?.obj("strategies")?.obj(id)?.loc()?.ifBlank { id } ?: id
fun Ui.symbolsKey(): String = if (state?.str("mode") != "paper" || settings?.str("paper_feed") == "broker") "broker" else "binance"
fun Ui.symbols(): List<String> = settings?.obj("symbols")?.optJSONArray(symbolsKey()).strings()

@Composable
fun HomeScreen(ui: Ui, go: (Int) -> Unit, preset: List<Candle>? = null) {
    val s = ui.state!!
    val acc = s.optJSONObject("account")
    val cur = acc?.str("currency") ?: ""
    val stats = s.obj("stats")
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), Arrangement.spacedBy(14.dp)) {
        Header(ui, s)
        if (ui.link != Link.ON) Banner(if (ui.local) t("المحرك يعيد التشغيل الآن.", "The engine is restarting.") else t("انقطع الاتصال بالسيرفر، والبوت يواصل عمله هناك. الأرقام قد تكون قديمة.", "Lost the server link. The bot keeps working there; these numbers may be old."), C.down)
        s.optJSONObject("halt")?.let { h ->
            if (h.str("code") == "emergency") Banner(h.loc(), C.down, t("إلغاء الطوارئ", "Reset")) { Hub.act("POST", "/api/emergency/reset") } else Banner(h.loc(), C.gold)
        }
        s.optJSONObject("account_error")?.let { Banner(it.loc(), C.down) }

        Panel {
            Text(t("نتيجة اليوم", "Today"), style = MaterialTheme.typography.bodyMedium, color = C.dim)
            Text(money(acc?.num("day_pnl"), cur, true), style = MaterialTheme.typography.displaySmall, color = tone(acc?.num("day_pnl")), maxLines = 1)
            Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp)) {
                Stat(t("الرصيد", "Balance"), money(acc?.num("balance")))
                Stat(t("رأس المال الحالي", "Equity"), money(acc?.num("equity")))
                Stat(t("غير محققة", "Floating"), money(acc?.num("floating"), sign = true), tone(acc?.num("floating")))
            }
            if (acc == null) Note(t("بانتظار أول سعر من السوق", "Waiting for the first market price"))
        }

        StartStop(ui, s)
        if (s.str("style") == "fast") FastPanel(ui, s)
        ChartPanel(ui, s, preset)

        Panel {
            Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp)) {
                Stat(t("محققة", "Realized"), money(stats.num("realized"), sign = true), tone(stats.num("realized")))
                Stat(t("الصفقات الناجحة", "Win rate"), pct(stats.num("win_rate")))
                Stat(t("أقصى تراجع", "Drawdown"), pct(stats.num("max_drawdown")))
            }
            Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp)) {
                Stat(t("الأسبوع", "Week"), money(acc?.num("week_pnl"), sign = true), tone(acc?.num("week_pnl")))
                Stat(t("عامل الربح", "Profit factor"), plain(stats.num("profit_factor")))
                Stat(t("صفقات مغلقة", "Closed"), plain(stats.num("trades")))
            }
        }

        val open = s.arr("open")
        if (open.isNotEmpty()) Panel {
            Title(t("الصفقات المفتوحة", "Open trades"))
            open.forEach { TradeRow(ui, it, cur) { go(1) } }
        }
        if (s.optInt("pending") > 0) Banner(t("إشارات بانتظار موافقتك", "Signals need your approval"), C.gold, t("عرض", "View")) { go(2) }

        MarketPanel(s)
        EmergencyButton(s)
    }
}

@Composable
private fun Header(ui: Ui, s: JSONObject) = Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(10.dp), Alignment.CenterVertically) {
    Column(Modifier.weight(1f)) {
        Text(t("بوت هيثم", "Haitham Bot"), style = MaterialTheme.typography.titleLarge, color = C.goldSoft)
        Row(Modifier, Arrangement.spacedBy(6.dp), Alignment.CenterVertically) {
            Dot(if (ui.link == Link.ON) C.up else C.down); Text(if (ui.local) t("المحرك", "Engine") else t("السيرفر", "Server"), style = MaterialTheme.typography.bodySmall, color = C.dim)
            Spacer(Modifier.size(6.dp))
            val b = s.obj("broker").str("state")
            val (col, name) = when {
                b == "connected" -> C.up to s.obj("broker").str("label").ifBlank { t("الوسيط", "Broker") }
                b == "connecting" -> C.gold to t("جارٍ ربط الوسيط", "Connecting broker")
                b == "error" || b == "disconnected" -> C.down to t("الوسيط غير متصل", "Broker offline")
                else -> (if (s.optBoolean("feed_ok")) C.up else C.down) to t("الأسعار", "Prices")
            }
            Dot(col); Text(name, style = MaterialTheme.typography.bodySmall, color = C.dim, maxLines = 1)
        }
    }
    val real = s.str("mode") != "paper" && s.obj("broker").opt("demo") != true
    Tag(modeName(s.str("mode")) + if (real) t(" · حقيقي", " · real") else "", if (real) C.down else C.gold)
}

@Composable
private fun ChartPanel(ui: Ui, s: JSONObject, preset: List<Candle>?) {
    val syms = ui.symbols()
    var sym by rememberSaveable { mutableStateOf("") }
    if (sym !in syms) sym = syms.firstOrNull() ?: ""
    var tf by rememberSaveable { mutableStateOf("M15") }
    var data by remember(sym, tf) { mutableStateOf(preset ?: emptyList()) }
    var err by remember(sym, tf) { mutableStateOf<String?>(null) }
    LaunchedEffect(sym, tf, ui.link == Link.ON) {
        while (preset == null && sym.isNotBlank()) {
            try {
                data = candles((Hub.get("/api/candles?symbol=${java.net.URLEncoder.encode(sym, "UTF-8")}&timeframe=$tf&limit=90") as JSONObject).optJSONArray("rows")); err = null
            } catch (e: ApiError) { err = if (Hub.ar) e.ar else e.en }
            delay(30_000)
        }
    }
    Panel {
        if (syms.isEmpty()) { Note(t("لم تختر أي أصل بعد. أضفه من الإعدادات.", "No instruments yet. Add them in Settings.")); return@Panel }
        Chips(syms, { it == sym }, { it }) { sym = it }
        val px = s.obj("prices").optJSONObject(sym)
        val bid = px?.num("bid")
        Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween, Alignment.CenterVertically) {
            Text(price(bid), style = MaterialTheme.typography.headlineSmall, color = C.text)
            if (px != null) Text(t("السبريد ", "Spread ") + plain((px.num("ask") ?: 0.0) - (bid ?: 0.0)), style = MaterialTheme.typography.bodySmall, color = C.dim)
        }
        val lv = s.arr("open").filter { it.str("symbol") == sym }.flatMap {
            listOfNotNull(it.num("entry")?.let { p -> Level(p, C.text, false) }, it.num("sl")?.let { p -> Level(p, C.down, true) }, it.num("tp")?.let { p -> Level(p, C.up, true) })
        }
        if (data.size > 1) CandleChart(data, bid, lv)
        else Box(Modifier.fillMaxWidth().height(210.dp), Alignment.Center) { Note(err ?: t("جارٍ تحميل الشموع", "Loading candles")) }
        Chips(listOf("M5", "M15", "H1", "H4", "D1"), { it == tf }, { it }) { tf = it }
    }
}

@Composable
private fun StartStop(ui: Ui, s: JSONObject) {
    val on = s.optBoolean("running")
    var ask by remember { mutableStateOf(false) }
    val col = if (on) C.down else C.up
    Column(Modifier.fillMaxWidth(), Arrangement.spacedBy(10.dp), Alignment.CenterHorizontally) {
        Box(
            Modifier.size(128.dp).clip(CircleShape).background(col.copy(alpha = .12f)).padding(11.dp).clip(CircleShape).background(col)
                .border(2.dp, C.text.copy(alpha = .18f), CircleShape)
                .clickable(!ui.busy, role = Role.Button, onClickLabel = if (on) "Stop" else "Start") {
                    if (!on) Hub.act("POST", "/api/start") else if (s.arr("open").isEmpty()) Hub.act("POST", "/api/stop") else ask = true
                },
            Alignment.Center,
        ) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Icon(if (on) Icons.Rounded.Stop else Icons.Rounded.PlayArrow, null, Modifier.size(46.dp), if (on) C.text else C.ink)
                Text(if (on) "STOP" else "START", style = MaterialTheme.typography.labelLarge, color = if (on) C.text else C.ink)
            }
        }
        val n = ui.symbols().size
        Note(
            if (on && s.str("style") == "fast") t("البوت يعمل · سكالبينج سريع · لوت ", "Running · fast scalping · lot ") + plain(ui.settings?.obj("fast")?.num("lot"))
            else if (on) t("البوت يعمل · عدد الأصول $n · الإطار ", "Running: watching $n instruments on ") + ltr(s.str("timeframe"))
            else t("البوت متوقف ولن يفتح صفقات جديدة", "Stopped: no new trades will open"),
        )
    }
    if (ask) AlertDialog(
        { ask = false }, { TextButton({ ask = false; Hub.act("POST", "/api/stop", json("close" to true)) }) { Text(t("إيقاف وإغلاق الصفقات", "Stop and close trades"), color = C.down) } },
        dismissButton = { TextButton({ ask = false; Hub.act("POST", "/api/stop") }) { Text(t("إيقاف فقط", "Stop only"), color = C.gold) } },
        title = { Text(t("إيقاف البوت", "Stop the bot")) }, containerColor = C.card,
        text = { Note(t("لديك صفقات مفتوحة. عند الإيقاف فقط تبقى محمية بوقف الخسارة والهدف.", "You have open trades. With Stop only they stay protected by their stop loss and target.")) },
    )
}

@Composable
private fun FastPanel(ui: Ui, s: JSONObject) = Panel {
    val run = s.optJSONObject("session")
    val f = ui.settings!!.obj("fast")
    Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp)) {
        Stat(t("نتيجة الجلسة", "Session"), money(run?.num("pnl"), sign = true), tone(run?.num("pnl")))
        Stat(t("أقصى خسارة", "Max loss"), money(f.num("session_loss")))
        Stat(t("هدف الجلسة", "Target"), f.num("session_target").let { if (it == null || it == 0.0) "—" else money(it) })
    }
    s.arr("fast").forEach { Pair2(it.str("symbol"), it.loc(), if (it.has("wait")) C.gold else C.text) }
}

@Composable
private fun MarketPanel(s: JSONObject) {
    val rows = if (s.str("style") == "fast") emptyList() else s.arr("market")
    val next = s.obj("news").arr("next")
    if (rows.isEmpty() && next.isEmpty()) return
    Panel {
        if (rows.isNotEmpty()) Title(t("حالة السوق", "Market state"))
        rows.forEach { m ->
            Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
                Text(m.str("symbol"), Modifier.weight(1f), style = MaterialTheme.typography.labelLarge, color = C.text, maxLines = 1)
                Tag(m.loc(), when (m.str("regime")) { "trend_up" -> C.up; "trend_down" -> C.down; "volatile" -> C.gold; else -> C.dim })
                Text(ltr("RSI ${m.num("rsi")?.toInt()}  ADX ${m.num("adx")?.toInt()}"), style = MaterialTheme.typography.bodySmall, color = C.dim)
            }
        }
        if (next.isNotEmpty()) {
            Title(t("أخبار قوية قادمة", "Upcoming high-impact news"))
            next.take(3).forEach { Pair2(ltr("${it.str("cur")} · ${it.str("title")}"), time(it.num("ts"))) }
        }
    }
}

@Composable
private fun EmergencyButton(s: JSONObject) {
    var ask by remember { mutableStateOf(false) }
    Big(t("طوارئ: أوقف كل شيء", "Emergency stop"), Modifier.fillMaxWidth(), C.down, icon = Icons.Rounded.Warning) { ask = true }
    if (!ask) return
    val live = s.str("mode") != "paper"
    AlertDialog(
        { ask = false }, {}, title = { Text(t("ماذا أفعل بالصفقات المفتوحة؟", "What about open trades?")) }, containerColor = C.card,
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                fun run(c: String) { ask = false; Hub.act("POST", "/api/emergency", json("close" to c), t("توقف كل شيء", "Everything stopped")) }
                Big(t("إغلاق صفقات البوت", "Close the bot's trades"), Modifier.fillMaxWidth(), C.down) { run("bot") }
                if (live) Big(t("إغلاق كل صفقات الحساب", "Close every account trade"), Modifier.fillMaxWidth(), C.down) { run("all") }
                Big(t("إبقاؤها بوقف الخسارة", "Keep them with stop loss"), Modifier.fillMaxWidth(), C.raised) { run("none") }
                TextButton({ ask = false }, Modifier.fillMaxWidth()) { Text(t("إلغاء", "Cancel"), color = C.dim) }
            }
        },
    )
}
