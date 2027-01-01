package com.haitham.bot.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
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
import com.haitham.bot.json
import com.haitham.bot.num
import com.haitham.bot.obj
import com.haitham.bot.objects
import com.haitham.bot.str
import com.haitham.bot.strings
import kotlinx.coroutines.delay
import org.json.JSONArray
import org.json.JSONObject

@Composable
fun LabScreen(ui: Ui, preset: JSONObject? = null) {
    var report by remember { mutableStateOf(preset) }
    report?.let { if (it.str("kind") == "fast") FastReport(ui, it) { report = null } else Report(ui, it) { report = null }; return }
    val schema = ui.schema!!
    val hasBroker = ui.state!!.obj("broker").str("state") == "connected"
    var src by rememberSaveable { mutableStateOf(if (ui.symbolsKey() == "broker") "broker" else "binance") }
    val syms = ui.settings!!.obj("symbols").optJSONArray(src).strings()
    var sym by rememberSaveable { mutableStateOf("") }
    if (sym !in syms) sym = syms.firstOrNull() ?: ""
    var tf by rememberSaveable { mutableStateOf(ui.settings.str("timeframe")) }
    var strat by rememberSaveable { mutableStateOf(if (ui.settings.str("style") == "fast") "fast" else "trend") }
    var rows by remember { mutableStateOf<List<JSONObject>>(emptyList()) }
    var tips by remember { mutableStateOf<List<JSONObject>>(emptyList()) }
    val running = rows.any { it.str("status") == "running" }
    LaunchedEffect(ui.revision) {
        while (true) {
            runCatching {
                rows = (Hub.get("/api/backtests") as JSONArray).objects()
                tips = (Hub.get("/api/proposals") as JSONArray).objects()
            }
            if (rows.none { it.str("status") == "running" }) break
            delay(2000)
        }
    }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), Arrangement.spacedBy(14.dp)) {
        Panel {
            Title(t("اختبار استراتيجية", "Test a strategy"), t("على أسعار تاريخية حقيقية مع السبريد والانزلاق والعمولة، وبإعداداتك الحالية.", "On real past prices with spread, slippage and commission, using your current settings."))
            if (hasBroker) Chips(listOf("broker", "binance"), { it == src }, { if (it == "broker") t("أسعار وسيطك", "Your broker") else "Binance" }) { src = it }
            Chips(syms, { it == sym }, { it }) { sym = it }
            val names = schema.obj("strategies")
            Chips(listOf("fast") + names.keys().asSequence().toList(), { it == strat }, { ui.strategy(it) }) { strat = it }
            if (strat == "fast") Note(t("يختبر إعداداتك الحالية (اللوت والهدف والوقف) على آخر 3 أيام من أسعار حقيقية كل ثانية.", "Tests your current lot, target and stop on the last 3 days of real one-second prices."))
            else Note(names.obj(strat).loc("desc_"))
            if (strat != "fast") Chips(schema.optJSONArray("timeframes").strings(), { it == tf }, { it }) { tf = it }
            if (running) { LinearProgressIndicator(Modifier.fillMaxWidth(), C.gold, C.raised); Note(t("الاختبار يعمل على السيرفر", "Testing on the server")) }
            Big(t("ابدأ الاختبار", "Run test"), Modifier.fillMaxWidth(), enabled = !running && !ui.busy && sym.isNotBlank()) {
                Hub.act("POST", "/api/backtests", json("symbol" to sym, "timeframe" to tf, "strategy" to strat, "source" to src))
            }
        }
        if (tips.isNotEmpty()) Panel {
            Title(t("اقتراحات وحدة التحليل", "Analyst suggestions"), t("لا يتغير شيء دون موافقتك.", "Nothing changes without your approval."))
            tips.forEach { p ->
                if (p.str("strategy").isNotBlank()) Text(ui.strategy(p.str("strategy")), style = MaterialTheme.typography.labelLarge, color = C.gold)
                Note(p.loc(), C.text)
                Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(10.dp)) {
                    Big(t("تطبيق", "Apply"), Modifier.weight(1f), enabled = !ui.busy) { Hub.act("POST", "/api/proposals/${p.optLong("id")}/approve", ok = t("طُبق الاقتراح", "Applied")) }
                    Big(t("تجاهل", "Dismiss"), Modifier.weight(1f), C.raised, !ui.busy) { Hub.act("POST", "/api/proposals/${p.optLong("id")}/reject") }
                }
            }
        }
        val perf = ui.state.obj("stats").arr("by_strategy")
        if (perf.isNotEmpty()) Panel {
            Title(t("أداء الاستراتيجيات الفعلي", "Actual strategy results"))
            perf.forEach { Pair2("${ui.strategy(it.str("strategy"))} (${it.optInt("trades")})", money(it.num("pnl"), sign = true), tone(it.num("pnl"))) }
        }
        Panel {
            Title(t("الاختبارات السابقة", "Past tests"), t("النتائج المعروضة من بيانات لم تُستخدم في الضبط.", "Results shown are from data not used for tuning."))
            if (rows.isEmpty()) Note(t("لا توجد اختبارات بعد.", "No tests yet."))
            rows.forEach { r ->
                val done = r.str("status") == "done"; val oos = r.obj("summary").obj("oos")
                Row(
                    Modifier.fillMaxWidth().clickable(done) { Hub.load("/api/backtests/${r.optLong("id")}") { report = it } }.padding(vertical = 8.dp),
                    Arrangement.spacedBy(10.dp), Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text("${r.str("symbol")} ${ltr(r.str("tf"))} · ${ui.strategy(r.str("strategy"))}", style = MaterialTheme.typography.labelLarge, color = C.text)
                        Text(
                            when (r.str("status")) {
                                "done" -> t("عامل الربح ", "Profit factor ") + plain(oos.num("profit_factor")) + t(" · صفقات ", " · trades ") + oos.optInt("trades")
                                "error" -> r.obj("error").loc(); else -> t("قيد التنفيذ", "Running")
                            }, style = MaterialTheme.typography.bodySmall, color = C.dim,
                        )
                    }
                    if (done) if (r.optInt("passed") == 1) Tag(t("اجتاز", "Passed"), C.up) else Tag(t("لم يجتز", "Failed"), C.down)
                }
            }
        }
    }
}

@Composable
private fun FastReport(ui: Ui, r: JSONObject, back: () -> Unit) {
    BackHandler(onBack = back)
    val ok = r.obj("verdict").optBoolean("passed"); val all = r.obj("all")
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), Arrangement.spacedBy(14.dp)) {
        Big(t("رجوع", "Back"), color = C.raised, onClick = back)
        Title("${ui.strategy("fast")} · ${r.str("symbol")}", "${time(r.num("from"))} — ${time(r.num("to"))}")
        Panel {
            Text(if (ok) t("اجتاز الاختبار", "Passed the test") else t("لم يجتز الاختبار", "Did not pass"), style = MaterialTheme.typography.headlineSmall, color = if (ok) C.up else C.down)
            Text(money(all.num("net"), "USD", true), style = MaterialTheme.typography.displaySmall, color = tone(all.num("net")))
            Note(t("صافي النتيجة بعد السبريد، بلوت ", "Net result after the spread, with lot ") + plain(r.num("lot")))
            Note(if (ok) t("يستحق التجربة على الحساب التجريبي. هذا ليس وعدًا بالربح.", "Worth trying on paper. This is not a promise of profit.") else t("لا تستخدم هذه الإعدادات بمال حقيقي.", "Do not use these settings with real money."))
            r.obj("verdict").arr("checks").forEach { c ->
                Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(10.dp), Alignment.CenterVertically) {
                    Dot(if (c.optBoolean("ok")) C.up else C.down); Text(c.loc(), Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium, color = C.text)
                    Text(ltr(if (c.isNull("value")) "—" else c.optString("value")), style = MaterialTheme.typography.labelLarge, color = C.dim)
                }
            }
        }
        Panel {
            val eq = r.optJSONArray("equity") ?: JSONArray()
            Title(t("مسار الربح والخسارة", "Profit and loss over time")); LineChart((0 until eq.length()).map { eq.optDouble(it) }, base = 0.0)
        }
        Panel {
            Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp)) {
                Stat(t("الصفقات", "Trades"), plain(all.num("trades"))); Stat(t("نسبة النجاح", "Win rate"), pct(all.num("win_rate"))); Stat(t("عامل الربح", "Profit factor"), plain(all.num("profit_factor")))
            }
            Pair2(t("أقصى تراجع", "Largest drop"), money(all.num("max_drawdown"), "USD"))
            Pair2(t("السبريد المحتسب", "Spread charged"), plain(r.num("spread")))
            Pair2(t("هدف الصفقة", "Target per trade"), money(r.num("target_money"), "USD")); Pair2(t("وقف الصفقة", "Stop per trade"), money(r.num("stop_money"), "USD"))
            if (r.optBoolean("token")) Note(t("تاريخ الذهب بالثواني مأخوذ من عملة PAXG المرتبطة بالذهب، فالنتيجة تقريبية.", "One-second gold history comes from the gold-backed PAXG token, so the result is approximate."))
        }
    }
}

@Composable
private fun Report(ui: Ui, r: JSONObject, back: () -> Unit) {
    BackHandler(onBack = back)
    val v = r.obj("verdict"); val ok = v.optBoolean("passed"); val wf = r.obj("walk_forward"); val costs = r.obj("costs")
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), Arrangement.spacedBy(14.dp)) {
        Big(t("رجوع", "Back"), color = C.raised, onClick = back)
        Title("${r.str("symbol")} · ${ltr(r.str("timeframe"))} · ${ui.strategy(r.str("strategy"))}", "${r.optInt("bars")} ${t("شمعة", "candles")} · ${day(r.obj("full").num("from"))} — ${day(r.obj("full").num("to"))}")
        Panel {
            Text(if (ok) t("اجتاز الاختبار", "Passed the test") else t("لم يجتز الاختبار", "Did not pass"), style = MaterialTheme.typography.headlineSmall, color = if (ok) C.up else C.down)
            Note(if (ok) t("يستحق التجربة على الحساب التجريبي. هذا ليس وعدًا بالربح.", "Worth trying on paper. This is not a promise of profit.") else t("لا تستخدم هذه التركيبة بمال حقيقي.", "Do not use this combination with real money."))
            v.arr("checks").forEach { c ->
                Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(10.dp), Alignment.CenterVertically) {
                    Dot(if (c.optBoolean("ok")) C.up else C.down); Text(c.loc(), Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium, color = C.text)
                    Text(ltr(if (c.isNull("value")) "—" else c.optString("value")), style = MaterialTheme.typography.labelLarge, color = C.dim)
                }
            }
            val n = r.optInt("tests_on_symbol")
            if (n > 5) Note(t("أجريت $n اختبارًا على هذا الأصل. كلما زادت المحاولات زاد احتمال نجاح إحداها بالصدفة.", "You ran $n tests on this instrument. The more you try, the likelier one passes by luck."), C.gold)
        }
        Panel {
            Title(t("منحنى رأس المال", "Equity curve"))
            val eq = r.obj("full").optJSONArray("equity") ?: JSONArray()
            LineChart((0 until eq.length()).map { eq.getJSONArray(it).getDouble(1) }, base = r.num("balance"))
        }
        Metrics(t("خارج العينة (آخر 30%)", "Out of sample (last 30%)"), r.obj("out_of_sample"))
        Metrics(t("داخل العينة (أول 70%)", "In sample (first 70%)"), r.obj("in_sample"))
        Metrics(t("كامل الفترة", "Whole period"), r.obj("full"))
        Panel {
            Title("Walk-Forward", t("ضبط على فترة ثم اختبار على الفترة التالية التي لم يرها.", "Tune on one period, then test on the next unseen one."))
            wf.arr("folds").forEachIndexed { i, f ->
                if (f.optInt("trades") == 0) Pair2("${i + 1}", t("صفقات غير كافية", "Too few trades"))
                else Pair2("${i + 1} · ${f.optInt("trades")} ${t("صفقة", "trades")}", ltr("${f.num("return_pct")}%"), tone(f.num("return_pct")))
            }
            Pair2(t("متوسط الصفقة", "Average trade"), ltr("${wf.num("expectancy_r")}R"), tone(wf.num("expectancy_r")))
        }
        Panel {
            Title(t("التكاليف المحتسبة", "Costs included"))
            Pair2(t("السبريد", "Spread"), plain(costs.num("spread"))); Pair2(t("الانزلاق", "Slippage"), ltr("${costs.num("slippage_pct")}%"))
            Pair2(t("العمولة لكل جهة", "Commission per side"), if ((costs.num("commission_pct") ?: 0.0) > 0) ltr("%.3f%%".format(java.util.Locale.US, costs.num("commission_pct")!! * 100)) else plain(costs.num("commission_per_lot")))
            Note(t("لا تشمل رسوم التبييت (Swap).", "Overnight swap is not included."))
            Pair2(t("الشراء والاحتفاظ لنفس الفترة", "Buy and hold, same period"), ltr("${r.num("buy_hold_pct")}%"))
        }
    }
}

@Composable
private fun Metrics(name: String, m: JSONObject) = Panel {
    Title(name)
    Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp)) {
        Stat(t("العائد", "Return"), ltr("${m.num("return_pct")}%"), tone(m.num("return_pct"))); Stat(t("عامل الربح", "Profit factor"), plain(m.num("profit_factor"))); Stat("Sharpe", plain(m.num("sharpe")))
    }
    Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp)) {
        Stat(t("أقصى تراجع", "Drawdown"), pct(m.num("max_drawdown_pct"))); Stat(t("نسبة النجاح", "Win rate"), pct(m.num("win_rate"))); Stat(t("الصفقات", "Trades"), plain(m.num("trades")))
    }
    Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp)) {
        Stat(t("ربح/خسارة", "Win/loss"), plain(m.num("avg_win_loss"))); Stat(t("متوسط R", "Avg R"), plain(m.num("expectancy_r"))); Stat("", "")
    }
}
