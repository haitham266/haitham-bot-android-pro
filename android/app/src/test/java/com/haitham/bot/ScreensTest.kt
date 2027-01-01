package com.haitham.bot

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import com.github.takahirom.roborazzi.captureRoboImage
import com.haitham.bot.ui.BotTheme
import com.haitham.bot.ui.C
import com.haitham.bot.ui.HomeScreen
import com.haitham.bot.ui.LabScreen
import com.haitham.bot.ui.Main
import com.haitham.bot.ui.PairScreen
import com.haitham.bot.ui.SettingsScreen
import com.haitham.bot.ui.SignalsScreen
import com.haitham.bot.ui.TradesScreen
import com.haitham.bot.ui.candles
import org.json.JSONObject
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** Draws every screen from data produced by the real engine code. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w400dp-h1500dp-xhdpi")
class ScreensTest {
    @get:Rule val rule = createComposeRule()
    private val fx = JSONObject(javaClass.getResource("/fixtures.json")!!.readText())
    private val ui get() = Ui(true, true, Link.ON, fx.obj("state"), fx.obj("settings"), fx.obj("schema"), arabic = Hub.ar)

    @Before fun init() = Hub.init(RuntimeEnvironment.getApplication())

    private fun shot(name: String, arabic: Boolean = true, body: @Composable () -> Unit) {
        Hub.setArabic(arabic)
        rule.setContent { BotTheme(arabic) { Box(Modifier.fillMaxSize().background(C.ink)) { body() } } }
        rule.waitForIdle()
        rule.onRoot().captureRoboImage("build/screens/$name.png")
    }

    private val candleUi get() = ui.copy(
        state = JSONObject(fx.obj("state").toString()).put("style", "candles"), settings = JSONObject(fx.obj("settings").toString()).put("style", "candles"))

    @Test fun fastHome() = shot("20_fast_home") { HomeScreen(ui.copy(local = true), {}, candles(fx.optJSONArray("candles"))) }
    @Test fun style() = shot("21_style") { SettingsScreen(ui, "style") }
    @Test fun engine() = shot("22_engine") { SettingsScreen(ui.copy(local = true), "engine") }
    @Test fun fastReport() = shot("23_fast_report") { LabScreen(ui, fx.obj("fast_report")) }
    @Test fun pair() = shot("01_pair") { PairScreen(Ui(ready = true)) }
    @Test fun home() { shot("02_home") { HomeScreen(ui, {}, candles(fx.optJSONArray("candles"))) }; rule.onNodeWithText("STOP").assertIsDisplayed() }
    @Test fun homeEnglish() = shot("03_home_en", false) { HomeScreen(ui, {}, candles(fx.optJSONArray("candles"))) }
    @Test fun trades() = shot("04_trades") { TradesScreen(ui, fx.arr("trades")) }
    @Test fun signals() = shot("05_signals") { SignalsScreen(ui, fx.arr("signals")) }
    @Test fun lab() = shot("06_lab") { LabScreen(candleUi) }
    @Test fun report() = shot("07_report") { LabScreen(ui, fx.obj("report")) }
    @Test fun settings() = shot("08_settings") { Main(ui, 4) }
    @Test fun broker() = shot("09_broker") { SettingsScreen(ui, "broker") }
    @Test fun risk() = shot("10_risk") { SettingsScreen(ui, "risk") }
    @Test fun strategies() = shot("11_strategies") { SettingsScreen(ui, "strategies") }
    @Test fun mode() = shot("12_mode") { SettingsScreen(ui, "mode") }
    @Test fun symbols() = shot("13_symbols") { SettingsScreen(ui, "symbols") }
    @Test fun alerts() = shot("14_alerts") { SettingsScreen(ui, "alerts") }
}
