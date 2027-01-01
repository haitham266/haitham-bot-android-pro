package com.haitham.bot.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.haitham.bot.Hub
import com.haitham.bot.Ui
import com.haitham.bot.arr
import com.haitham.bot.num
import com.haitham.bot.objects
import com.haitham.bot.str
import org.json.JSONArray
import org.json.JSONObject

fun exitName(r: String) = when (r) {
    "sl" -> t("وقف الخسارة", "Stop loss"); "tp" -> t("تحقق الهدف", "Target hit"); "trail" -> t("وقف متحرك", "Trailing stop")
    "manual" -> t("إغلاق يدوي", "Closed by you"); "limit" -> t("حد الخسارة", "Loss limit"); "emergency" -> t("زر الطوارئ", "Emergency stop")
    "time" -> t("انتهى وقتها", "Time limit"); "session" -> t("نهاية الجلسة", "Session end")
    "day_end" -> t("نهاية اليوم", "End of day"); "stop_out" -> t("نقص الهامش", "Margin stop-out"); "no_stop" -> t("تعذر وضع الوقف", "No stop possible")
    "partial" -> t("إغلاق جزئي", "Partial"); "end" -> t("نهاية البيانات", "End of data"); else -> t("أغلقها الوسيط", "Closed at broker")
}

@Composable
fun TradeRow(ui: Ui, x: JSONObject, cur: String, onClick: () -> Unit) =
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(vertical = 6.dp), Arrangement.spacedBy(10.dp), Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Row(Modifier, Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
                Text(x.str("symbol"), style = MaterialTheme.typography.labelLarge, color = C.text); Tag(sideName(x.str("side")), sideColor(x.str("side")))
            }
            Text("${ui.strategy(x.str("strategy"))} · ${plain(x.num("volume"))} @ ${price(x.num("entry"))}", style = MaterialTheme.typography.bodySmall, color = C.dim, maxLines = 1)
        }
        if (x.str("status") == "sending") Tag(t("قيد التأكيد", "Confirming"), C.gold)
        else Text(money(x.num("profit"), cur, true), style = MaterialTheme.typography.titleMedium, color = tone(x.num("profit")))
    }

@Composable
fun Reasons(x: JSONObject) = Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
    val r = x.arr("reasons")
    if (r.isNotEmpty()) Text(t("أسباب الدخول", "Why it entered"), style = MaterialTheme.typography.labelMedium, color = C.gold)
    r.forEach { Text("•  " + it.loc(), style = MaterialTheme.typography.bodyMedium, color = C.text) }
}

@Composable
fun TradesScreen(ui: Ui, preset: List<JSONObject>? = null) {
    var tab by rememberSaveable { mutableIntStateOf(if (preset == null) 0 else 1) }
    var closed by remember { mutableStateOf(preset ?: emptyList()) }
    var equity by remember { mutableStateOf<List<Double>>(emptyList()) }
    var shown by rememberSaveable { mutableStateOf(-1L) }
    var ask by remember { mutableStateOf<JSONObject?>(null) }
    val cur = ui.state?.optJSONObject("account")?.str("currency") ?: ""
    LaunchedEffect(ui.revision, tab) {
        if (preset == null) runCatching {
            closed = (Hub.get("/api/trades?limit=100") as JSONArray).objects()
            val a = Hub.get("/api/equity?days=30") as JSONArray
            equity = (0 until a.length()).map { a.getJSONArray(it).getDouble(1) }
        }
    }
    val rows = if (tab == 0) ui.state!!.arr("open") else closed
    LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item { Chips(listOf(0, 1), { it == tab }, { if (it == 0) t("مفتوحة", "Open") else t("مغلقة", "Closed") }) { tab = it } }
        if (tab == 1 && equity.size > 2) item { Panel { Title(t("منحنى رأس المال، آخر 30 يومًا", "Equity, last 30 days")); LineChart(equity) } }
        if (rows.isEmpty()) item { Panel { Note(if (tab == 0) t("لا توجد صفقات مفتوحة الآن.", "No open trades right now.") else t("لم تُغلق أي صفقة بعد. ستظهر هنا مع نتيجتها وأسبابها.", "No closed trades yet. They will appear here with results and reasons.")) } }
        items(rows, { it.optLong("id") }) { x ->
            val id = x.optLong("id"); val live = tab == 0; val bad = x.str("status") == "rejected"
            Panel(Modifier.clickable { shown = if (shown == id) -1 else id }) {
                Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
                    Text(x.str("symbol"), style = MaterialTheme.typography.titleMedium, color = C.text); Tag(sideName(x.str("side")), sideColor(x.str("side")))
                    val v = x.num(if (live) "profit" else "pnl")
                    Text(if (bad) t("لم تُنفذ", "Not executed") else money(v, cur, true), Modifier.weight(1f), textAlign = androidx.compose.ui.text.style.TextAlign.End, style = MaterialTheme.typography.titleMedium, color = if (bad) C.dim else tone(v))
                }
                Text(
                    ui.strategy(x.str("strategy")) + " · " + time(x.num(if (live) "open_ts" else "close_ts") ?: x.num("created")) + if (live || bad) "" else " · " + exitName(x.str("exit_reason")),
                    style = MaterialTheme.typography.bodySmall, color = C.dim,
                )
                if (shown == id || live) {
                    HorizontalDivider(color = C.line)
                    Pair2(t("الدخول", "Entry"), price(x.num("entry")))
                    if (!live && !bad) Pair2(t("الخروج", "Exit"), price(x.num("exit")))
                    Pair2(t("وقف الخسارة", "Stop loss"), price(x.num("sl")), C.down)
                    Pair2(t("جني الأرباح", "Take profit"), price(x.num("tp")), C.up)
                    Pair2(t("الحجم", "Size"), plain(x.num("init_volume")))
                    Pair2(t("المخاطرة", "Risk"), money(x.num("risk_money"), cur))
                    if (!live && !bad) Pair2(t("العائد إلى المخاطرة", "Result in R"), ltr("${x.num("r") ?: "—"}R"))
                    if (!live && !bad) Pair2(t("العمولة", "Commission"), money(x.num("commission"), cur))
                    Reasons(x)
                    if (live && x.str("status") == "open") Big(t("إغلاق الصفقة", "Close trade"), Modifier.fillMaxWidth(), C.raised, !ui.busy) { ask = x }
                }
            }
        }
    }
    ask?.let { x -> Ask(t("إغلاق صفقة ${x.str("symbol")}؟", "Close ${x.str("symbol")}?"), t("تُغلق بسعر السوق الحالي.", "It closes at the current market price."), t("إغلاق", "Close"), C.down, { ask = null }) { Hub.act("POST", "/api/trades/${x.optLong("id")}/close", ok = t("أُغلقت الصفقة", "Trade closed")) } }
}

@Composable
fun SignalsScreen(ui: Ui, preset: List<JSONObject>? = null) {
    var rows by remember { mutableStateOf(preset ?: emptyList()) }
    LaunchedEffect(ui.revision, ui.state?.optInt("pending")) { if (preset == null) runCatching { rows = (Hub.get("/api/signals?limit=80") as JSONArray).objects() } }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item { Title(t("الإشارات", "Signals"), t("قوة الإشارة عدد الشروط المتحققة، وليست احتمال ربح.", "Strength counts the conditions met. It is not a chance of profit.")) }
        if (rows.isEmpty() && ui.state?.str("style") == "fast") item { Panel { Note(t("الأسلوب السريع يفتح الصفقات مباشرة. تجدها مع أسبابها في شاشة الصفقات.", "Fast style trades directly. See Trades for each trade and its reason.")) } }
        else if (rows.isEmpty()) item { Panel { Note(t("لا توجد إشارات بعد. يفحص البوت السوق عند إغلاق كل شمعة أثناء التشغيل.", "No signals yet. While running, the bot checks the market at every candle close.")) } }
        items(rows, { it.optLong("id") }) { x ->
            Panel {
                Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
                    Text(x.str("symbol"), style = MaterialTheme.typography.titleMedium, color = C.text); Tag(sideName(x.str("side")), sideColor(x.str("side")))
                    val (name, col) = when (x.str("status")) {
                        "pending" -> t("بانتظارك", "Waiting for you") to C.gold; "taken" -> t("نُفذت", "Taken") to C.up; "rejected" -> t("رفضتها", "You declined") to C.dim
                        "expired" -> t("انتهت", "Expired") to C.dim; else -> t("لم تُنفذ", "Skipped") to C.dim
                    }
                    Row(Modifier.weight(1f), Arrangement.End) { Tag(name, col) }
                }
                Text("${ui.strategy(x.str("strategy"))} · ${ltr(x.str("tf"))} · ${time(x.num("ts"))}", style = MaterialTheme.typography.bodySmall, color = C.dim)
                val st = x.optInt("strength")
                Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(10.dp), Alignment.CenterVertically) {
                    LinearProgressIndicator({ st / 100f }, Modifier.weight(1f), C.gold, C.raised); Text(ltr("$st%"), style = MaterialTheme.typography.labelLarge, color = C.gold)
                }
                val note = x.loc("note_")
                if (note.isNotBlank()) Note(t("السبب: ", "Why: ") + note, C.goldSoft)
                Pair2(t("السعر", "Price"), price(x.num("price"))); Pair2(t("الوقف / الهدف", "Stop / target"), price(x.num("sl")) + "  /  " + price(x.num("tp")))
                Reasons(x)
                if (x.str("status") == "pending") Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(10.dp)) {
                    Big(t("موافقة وتنفيذ", "Approve"), Modifier.weight(1f), C.up, !ui.busy) { Hub.act("POST", "/api/signals/${x.optLong("id")}/approve", ok = t("نُفذت الصفقة", "Trade executed")) }
                    Big(t("رفض", "Decline"), Modifier.weight(1f), C.raised, !ui.busy) { Hub.act("POST", "/api/signals/${x.optLong("id")}/reject") }
                }
            }
        }
    }
}
