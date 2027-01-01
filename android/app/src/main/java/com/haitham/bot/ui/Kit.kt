package com.haitham.bot.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextDirection
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.haitham.bot.Hub
import com.haitham.bot.R
import com.haitham.bot.str
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.abs

object C {
    val ink = Color(0xFF0B0B0D)
    val card = Color(0xFF151518)
    val raised = Color(0xFF202024)
    val line = Color(0xFF2C2C31)
    val gold = Color(0xFFD4AF37)
    val goldSoft = Color(0xFFF0DB9A)
    val up = Color(0xFF26C281)
    val down = Color(0xFFF0525B)
    val text = Color(0xFFF3F1EA)
    val dim = Color(0xFFA3A19A)
}

val Plex = FontFamily(Font(R.font.plex_regular), Font(R.font.plex_medium, FontWeight.Medium), Font(R.font.plex_bold, FontWeight.Bold))

@Composable
fun BotTheme(arabic: Boolean, content: @Composable () -> Unit) {
    val scheme = darkColorScheme(
        primary = C.gold, onPrimary = C.ink, background = C.ink, onBackground = C.text, surface = C.card, onSurface = C.text,
        surfaceVariant = C.raised, onSurfaceVariant = C.dim, error = C.down, outline = C.line, secondaryContainer = C.raised,
        surfaceContainer = C.card, surfaceContainerHigh = C.card, surfaceContainerHighest = C.raised, onSecondaryContainer = C.goldSoft,
    )
    fun st(size: Int, line: Int, w: FontWeight = FontWeight.Normal) = TextStyle(fontFamily = Plex, fontSize = size.sp, lineHeight = line.sp, fontWeight = w)
    val type = Typography(
        displaySmall = st(38, 46, FontWeight.Bold), headlineSmall = st(22, 32, FontWeight.Bold), titleMedium = st(17, 26, FontWeight.Medium),
        titleLarge = st(20, 30, FontWeight.Bold), bodyLarge = st(16, 26), bodyMedium = st(14, 23), bodySmall = st(12, 19),
        labelLarge = st(15, 22, FontWeight.Medium), labelMedium = st(13, 18, FontWeight.Medium), labelSmall = st(11, 16, FontWeight.Medium),
    )
    CompositionLocalProvider(LocalLayoutDirection provides if (arabic) LayoutDirection.Rtl else LayoutDirection.Ltr) {
        MaterialTheme(scheme, typography = type, content = content)
    }
}

fun t(a: String, e: String) = Hub.t(a, e)
fun JSONObject.loc(base: String = ""): String = str(base + if (Hub.ar) "ar" else "en")

// ---- formatting. U+2066/2069 isolate numbers so signs stay on the correct side in Arabic ----------
fun ltr(s: String) = "\u2066$s\u2069"
fun money(v: Double?, cur: String = "", sign: Boolean = false): String {
    if (v == null) return "—"
    val n = String.format(Locale.US, "%,.2f", abs(v))
    val s = if (v <= -0.005) "-" else if (sign && v >= 0.005) "+" else ""
    return ltr("$s$n${if (cur.isBlank()) "" else " $cur"}")
}
fun price(v: Double?): String = if (v == null) "—" else ltr(String.format(Locale.US, if (abs(v) >= 100) "%,.2f" else if (abs(v) >= 5) "%.3f" else "%.5f", v))
fun pct(v: Double?): String = if (v == null) "—" else ltr(String.format(Locale.US, "%.1f%%", v))
fun plain(v: Double?): String = if (v == null) "—" else ltr(if (v == v.toLong().toDouble()) v.toLong().toString() else String.format(Locale.US, "%.4f", v).trimEnd('0').trimEnd('.'))
fun time(ts: Double?): String = if (ts == null || ts <= 0) "—" else ltr(SimpleDateFormat("dd/MM HH:mm", Locale.US).format(Date((ts * 1000).toLong())))
fun tone(v: Double?) = if (v == null || abs(v) < 0.005) C.text else if (v > 0) C.up else C.down

// ---- building blocks -----------------------------------------------------------------------------
@Composable
fun Panel(modifier: Modifier = Modifier, pad: Dp = 16.dp, content: @Composable ColumnScope.() -> Unit) =
    Column(modifier.fillMaxWidth().clip(RoundedCornerShape(18.dp)).background(C.card).padding(pad), Arrangement.spacedBy(10.dp), content = content)

@Composable
fun Title(text: String, note: String? = null) = Column {
    Text(text, style = MaterialTheme.typography.titleMedium, color = C.text)
    if (note != null) Text(note, style = MaterialTheme.typography.bodySmall, color = C.dim)
}

@Composable
fun Note(text: String, color: Color = C.dim) = Text(text, style = MaterialTheme.typography.bodyMedium, color = color)

@Composable
fun Banner(text: String, color: Color, action: String? = null, onClick: () -> Unit = {}) =
    Row(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(color.copy(alpha = .14f)).padding(horizontal = 14.dp, vertical = 10.dp),
        Arrangement.spacedBy(10.dp), Alignment.CenterVertically,
    ) {
        Dot(color)
        Text(text, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium, color = C.text)
        if (action != null) TextButton(onClick) { Text(action, color = color) }
    }

@Composable
fun Dot(color: Color) = Box(Modifier.size(8.dp).clip(CircleShape).background(color))

@Composable
fun Pair2(label: String, value: String, color: Color = C.text) =
    Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween, Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium, color = C.dim)
        Spacer(Modifier.width(12.dp))
        Text(value, style = MaterialTheme.typography.labelLarge, color = color)
    }

@Composable
fun RowScope.Stat(label: String, value: String, color: Color = C.text) = Column(Modifier.weight(1f)) {
    Text(label, style = MaterialTheme.typography.bodySmall, color = C.dim, maxLines = 1)
    Text(value, style = MaterialTheme.typography.titleMedium, color = color, maxLines = 1)
}

@Composable
fun Tag(text: String, color: Color) = Text(
    text, Modifier.clip(RoundedCornerShape(8.dp)).background(color.copy(alpha = .15f)).padding(horizontal = 8.dp, vertical = 2.dp),
    style = MaterialTheme.typography.labelMedium, color = color, maxLines = 1,
)

@Composable
fun <T> Chips(items: List<T>, selected: (T) -> Boolean, label: (T) -> String, modifier: Modifier = Modifier, onClick: (T) -> Unit) =
    Row(modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), Arrangement.spacedBy(8.dp)) {
        items.forEach { i ->
            val on = selected(i)
            Box(
                Modifier.heightIn(min = 40.dp).clip(RoundedCornerShape(12.dp)).background(if (on) C.gold else C.raised)
                    .clickable(role = Role.Button) { onClick(i) }.semantics { stateDescription = if (on) "selected" else "" }
                    .padding(horizontal = 14.dp),
                Alignment.Center,
            ) { Text(label(i), style = MaterialTheme.typography.labelMedium, color = if (on) C.ink else C.text, maxLines = 1) }
        }
    }

@Composable
fun Big(text: String, modifier: Modifier = Modifier, color: Color = C.gold, enabled: Boolean = true, icon: ImageVector? = null, onClick: () -> Unit) =
    Button(
        onClick, modifier.heightIn(min = 52.dp), enabled, RoundedCornerShape(14.dp),
        ButtonDefaults.buttonColors(containerColor = color, contentColor = if (color == C.down || color == C.raised) C.text else C.ink, disabledContainerColor = C.raised, disabledContentColor = C.dim),
        contentPadding = PaddingValues(horizontal = 18.dp),
    ) {
        if (icon != null) { Icon(icon, null, Modifier.size(20.dp)); Spacer(Modifier.width(8.dp)) }
        Text(text, style = MaterialTheme.typography.labelLarge, maxLines = 1)
    }

@Composable
fun Toggle(title: String, note: String? = null, on: Boolean, enabled: Boolean = true, onChange: (Boolean) -> Unit) =
    Row(Modifier.fillMaxWidth().heightIn(min = 52.dp), Arrangement.spacedBy(12.dp), Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge, color = C.text)
            if (note != null) Text(note, style = MaterialTheme.typography.bodySmall, color = C.dim)
        }
        Switch(on, onChange, enabled = enabled, colors = SwitchDefaults.colors(checkedTrackColor = C.gold, checkedThumbColor = C.ink, uncheckedTrackColor = C.raised, uncheckedBorderColor = C.line, uncheckedThumbColor = C.dim))
    }

@Composable
fun Field(value: String, label: String, secret: Boolean = false, number: Boolean = false, lines: Int = 1, ltrText: Boolean = true, onChange: (String) -> Unit) =
    OutlinedTextField(
        value, onChange, Modifier.fillMaxWidth(), label = { Text(label) }, singleLine = lines == 1, minLines = lines, maxLines = maxOf(lines, 1) + 2 * (lines - 1),
        textStyle = MaterialTheme.typography.bodyLarge.copy(textDirection = if (ltrText) TextDirection.Ltr else TextDirection.Content),
        visualTransformation = if (secret) PasswordVisualTransformation() else VisualTransformation.None,
        keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, keyboardType = if (number) KeyboardType.Decimal else if (secret) KeyboardType.Password else KeyboardType.Text, imeAction = if (lines == 1) ImeAction.Done else ImeAction.Default),
        shape = RoundedCornerShape(14.dp),
        colors = OutlinedTextFieldDefaults.colors(unfocusedBorderColor = C.line, focusedBorderColor = C.gold, cursorColor = C.gold),
    )

private fun withUnit(v: Double?, unit: String) = when {
    unit.isBlank() -> plain(v)
    unit == "%" || unit == "×" || unit == "R" -> ltr(plain(v).filter { it.code !in 0x2066..0x2069 } + unit)
    else -> plain(v) + " " + if (unit.any { it in 'ء'..'ي' }) unit else ltr(unit)
}

fun day(ts: Double?): String = if (ts == null || ts <= 0) "—" else ltr(SimpleDateFormat("dd/MM/yyyy", Locale.US).format(Date((ts * 1000).toLong())))

/** A number that is saved when the keyboard's Done key or the save button is pressed. */
@Composable
fun NumberRow(title: String, value: Double?, unit: String = "", range: String? = null, onSave: (Double) -> Unit) {
    var edit by remember { mutableStateOf(false) }
    Row(
        Modifier.fillMaxWidth().heightIn(min = 52.dp).clip(RoundedCornerShape(10.dp)).clickable(role = Role.Button) { edit = true },
        Arrangement.SpaceBetween, Alignment.CenterVertically,
    ) {
        Text(title, Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge, color = C.text)
        Spacer(Modifier.width(12.dp))
        Text(withUnit(value, unit), style = MaterialTheme.typography.labelLarge, color = C.gold)
    }
    if (edit) {
        var txt by remember { mutableStateOf(value?.let { plain(it).filter { c -> c.isDigit() || c == '.' || c == '-' } } ?: "") }
        val focus = LocalFocusManager.current
        fun save() { ascii(txt).toDoubleOrNull()?.let { focus.clearFocus(); edit = false; onSave(it) } }
        AlertDialog(
            { edit = false }, { TextButton(::save) { Text(t("حفظ", "Save")) } }, dismissButton = { TextButton({ edit = false }) { Text(t("إلغاء", "Cancel"), color = C.dim) } },
            title = { Text(title, style = MaterialTheme.typography.titleMedium) },
            text = {
                Column {
                    OutlinedTextField(txt, { txt = it }, singleLine = true, suffix = { Text(unit) }, textStyle = MaterialTheme.typography.titleLarge,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal, imeAction = ImeAction.Done), keyboardActions = KeyboardActions { save() })
                    if (range != null) Text(t("المسموح: ", "Allowed: ") + range, Modifier.padding(top = 8.dp), style = MaterialTheme.typography.bodySmall, color = C.dim)
                }
            },
            containerColor = C.card,
        )
    }
}

/** Arabic-Indic digits typed on an Arabic keyboard become normal digits. */
fun ascii(s: String) = s.trim().map { c -> if (c in '٠'..'٩') '0' + (c - '٠') else if (c == '٫' || c == ',') '.' else c }.joinToString("")

@Composable
fun Ask(title: String, text: String, yes: String, color: Color = C.gold, onNo: () -> Unit, onYes: () -> Unit) = AlertDialog(
    onNo, { TextButton({ onNo(); onYes() }) { Text(yes, color = color) } }, dismissButton = { TextButton(onNo) { Text(t("إلغاء", "Cancel"), color = C.dim) } },
    title = { Text(title, style = MaterialTheme.typography.titleLarge) }, text = { Text(text, style = MaterialTheme.typography.bodyLarge, color = C.dim) }, containerColor = C.card,
)

val hair = BorderStroke(1.dp, C.line)
