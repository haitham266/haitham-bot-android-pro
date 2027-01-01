package com.haitham.bot.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Bolt
import androidx.compose.material.icons.rounded.CandlestickChart
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Science
import androidx.compose.material.icons.rounded.SwapVert
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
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
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.haitham.bot.Hub
import com.haitham.bot.Link
import com.haitham.bot.R
import com.haitham.bot.Ui

@Composable
fun App(locked: Boolean, onUnlock: () -> Unit) {
    val ui by Hub.ui.collectAsStateWithLifecycle()
    BotTheme(ui.arabic) {
        Box(Modifier.fillMaxSize().background(C.ink)) {
            when {
                locked -> LockScreen(onUnlock)
                !ui.paired -> PairScreen(ui)
                else -> Main(ui)
            }
        }
    }
}

@Composable
private fun LockScreen(onUnlock: () -> Unit) = Column(Modifier.fillMaxSize().padding(32.dp), Arrangement.spacedBy(20.dp, Alignment.CenterVertically), Alignment.CenterHorizontally) {
    Image(painterResource(R.drawable.ic_fg), null, Modifier.size(140.dp))
    Text(t("التطبيق مقفل", "App locked"), style = MaterialTheme.typography.headlineSmall, color = C.text)
    Big(t("فتح", "Unlock"), icon = Icons.Rounded.Lock, onClick = onUnlock)
}

@Composable
fun PairScreen(ui: Ui) {
    var text by rememberSaveable { mutableStateOf("") }
    val clip = LocalClipboardManager.current
    val snack = remember { SnackbarHostState() }
    Messages(ui, snack)
    Scaffold(snackbarHost = { Snack(ui, snack) }, containerColor = C.ink) { pad ->
        Column(
            Modifier.fillMaxSize().padding(pad).imePadding().verticalScroll(rememberScrollState()).padding(24.dp),
            Arrangement.spacedBy(16.dp),
        ) {
            Image(painterResource(R.drawable.ic_fg), null, Modifier.size(110.dp).align(Alignment.CenterHorizontally))
            Text(t("أين يعمل البوت؟", "Where should the bot run?"), Modifier.fillMaxWidth(), style = MaterialTheme.typography.headlineSmall, color = C.text, textAlign = TextAlign.Center)
            var server by rememberSaveable { mutableStateOf(false) }
            Panel {
                Title(t("على هذا الجوال", "On this phone"), t("بلا سيرفر. اترك الجوال مشحونًا ومتصلًا بالإنترنت.", "No server. Keep the phone charged and online."))
                Big(t("تشغيل على هذا الجوال", "Run on this phone"), Modifier.fillMaxWidth()) { Hub.startLocal() }
            }
            if (!server) {
                TextButton({ server = true }, Modifier.fillMaxWidth()) { Text(t("لدي سيرفر وأريد الربط به", "I have a server to pair with"), color = C.dim) }
                TextButton({ Hub.setArabic(!ui.arabic) }, Modifier.fillMaxWidth()) { Text(if (ui.arabic) "English" else "العربية", color = C.gold) }
                return@Column
            }
            Panel {
                Step(1, t("ثبّت المحرك على السيرفر مرة واحدة.", "Install the engine on your server once."))
                Step(2, t("في Termius اكتب الأمر:", "In Termius run:") + "  " + ltr("sudo hb pair"))
                Step(3, t("انسخ السطر الذي يبدأ بـ HB1 والصقه هنا.", "Copy the line that starts with HB1 and paste it here."))
            }
            Field(text, t("نص الربط", "Pairing text"), lines = 3) { text = it }
            Big(t("لصق من الحافظة", "Paste"), Modifier.fillMaxWidth(), C.raised) { clip.getText()?.let { text = it.text } }
            Big(if (ui.busy) t("جارٍ الربط…", "Pairing…") else t("ربط", "Pair"), Modifier.fillMaxWidth(), enabled = text.isNotBlank() && !ui.busy) { Hub.pair(text) }
            Big(if (ui.arabic) "English" else "العربية", Modifier.fillMaxWidth(), C.raised) { Hub.setArabic(!ui.arabic) }
        }
    }
}

@Composable
private fun Step(n: Int, text: String) = Text("$n.  $text", style = MaterialTheme.typography.bodyLarge, color = C.text)

@Composable
private fun Messages(ui: Ui, host: SnackbarHostState) = LaunchedEffect(ui.message) {
    ui.message?.let { host.showSnackbar(it.second); Hub.clearMessage() }
}

@Composable
private fun Snack(ui: Ui, host: SnackbarHostState) {
    var bad by remember { mutableStateOf(false) }
    ui.message?.let { bad = it.first }
    SnackbarHost(host) { Snackbar(it, containerColor = if (bad) C.down else C.gold, contentColor = if (bad) C.text else C.ink) }
}

@Composable
fun Main(ui: Ui, start: Int = 0) {
    var tab by rememberSaveable { mutableIntStateOf(start) }
    val snack = remember { SnackbarHostState() }
    Messages(ui, snack)
    BackHandler(tab != 0) { tab = 0 }
    val tabs = listOf(
        t("الرئيسية", "Home") to Icons.Rounded.CandlestickChart, t("الصفقات", "Trades") to Icons.Rounded.SwapVert,
        t("الإشارات", "Signals") to Icons.Rounded.Bolt, t("المختبر", "Lab") to Icons.Rounded.Science, t("الإعدادات", "Settings") to Icons.Rounded.Tune,
    )
    Scaffold(
        containerColor = C.ink, snackbarHost = { Snack(ui, snack) },
        bottomBar = {
            NavigationBar(containerColor = C.card) {
                tabs.forEachIndexed { i, (name, icon) ->
                    val badge = ui.state?.let { if (i == 1) it.optJSONArray("open")?.length() ?: 0 else if (i == 2) it.optInt("pending") else 0 } ?: 0
                    NavigationBarItem(
                        tab == i, { tab = i }, { BadgedBox({ if (badge > 0) Badge(containerColor = C.gold, contentColor = C.ink) { Text("$badge") } }) { Icon(icon, null) } },
                        label = { Text(name, style = MaterialTheme.typography.labelSmall, maxLines = 1) },
                        colors = NavigationBarItemDefaults.colors(selectedIconColor = C.ink, indicatorColor = C.gold, selectedTextColor = C.gold, unselectedIconColor = C.dim, unselectedTextColor = C.dim),
                    )
                }
            }
        },
    ) { pad ->
        Box(Modifier.fillMaxSize().padding(pad).imePadding()) {
            if (ui.state == null || ui.settings == null || ui.schema == null) {
                Column(Modifier.align(Alignment.Center).padding(32.dp), Arrangement.spacedBy(16.dp), Alignment.CenterHorizontally) {
                    if (ui.engineError != null) {
                        Note(t("تعذر تشغيل المحرك: ", "The engine could not start: ") + ui.engineError, C.down)
                        Big(t("إعادة المحاولة", "Try again")) { Hub.startLocal() }
                    } else {
                        CircularProgressIndicator(color = C.gold)
                        Note(if (ui.local) t("جارٍ تشغيل المحرك، أول مرة قد تأخذ نصف دقيقة", "Starting the engine; the first time can take half a minute") else t("جارٍ الاتصال بسيرفرك", "Connecting to your server"))
                    }
                    if (ui.link != Link.ON) Big(if (ui.local) t("رجوع", "Back") else t("إلغاء الربط", "Unpair"), color = C.raised) { Hub.forget() }
                }
            } else when (tab) {
                0 -> HomeScreen(ui, { tab = it })
                1 -> TradesScreen(ui)
                2 -> SignalsScreen(ui)
                3 -> LabScreen(ui)
                else -> SettingsScreen(ui)
            }
        }
    }
}
