package com.haitham.bot.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextMeasurer
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import org.json.JSONArray

data class Candle(val t: Long, val o: Double, val h: Double, val l: Double, val c: Double)
data class Level(val price: Double, val color: Color, val dashed: Boolean)

fun candles(a: JSONArray?): List<Candle> = if (a == null) emptyList() else (0 until a.length()).map {
    val r = a.getJSONArray(it); Candle(r.getLong(0), r.getDouble(1), r.getDouble(2), r.getDouble(3), r.getDouble(4))
}

/** Time always runs left to right, also in Arabic. */
@Composable
fun CandleChart(data: List<Candle>, live: Double?, levels: List<Level>, modifier: Modifier = Modifier, height: Dp = 210.dp) {
    val tm = rememberTextMeasurer()
    val label = MaterialTheme.typography.labelSmall
    CompositionLocalProvider(LocalLayoutDirection provides LayoutDirection.Ltr) {
        Canvas(modifier.fillMaxWidth().height(height).semantics { contentDescription = "candle chart, last price ${live ?: data.lastOrNull()?.c}" }) {
            if (data.size < 2) return@Canvas
            val shown = data.takeLast(70)
            val last = live ?: shown.last().c
            var hi = maxOf(shown.maxOf { it.h }, last)
            var lo = minOf(shown.minOf { it.l }, last)
            // Include trade levels only when they do not squash the candles.
            val span = hi - lo
            levels.forEach { if (it.price > lo - span && it.price < hi + span) { hi = maxOf(hi, it.price); lo = minOf(lo, it.price) } }
            val pad = (hi - lo) * .06 + 1e-9
            hi += pad; lo -= pad
            val axis = 62.dp.toPx()
            val w = size.width - axis
            fun y(p: Double) = ((hi - p) / (hi - lo) * size.height).toFloat()
            for (i in 1..3) { val yy = size.height * i / 4; drawLine(C.line, Offset(0f, yy), Offset(w, yy), 1f) }
            val step = w / shown.size
            shown.forEachIndexed { i, c ->
                val x = step * (i + .5f)
                val col = if (c.c >= c.o) C.up else C.down
                drawLine(col, Offset(x, y(c.h)), Offset(x, y(c.l)), 1.2.dp.toPx())
                val top = y(maxOf(c.o, c.c)); val h = maxOf(y(minOf(c.o, c.c)) - top, 1.5f)
                drawRect(col, Offset(x - step * .34f, top), Size(step * .68f, h))
            }
            fun line(p: Double, color: Color, dashed: Boolean, filled: Boolean) {
                if (p !in lo..hi) return
                val yy = y(p)
                drawLine(color, Offset(0f, yy), Offset(w, yy), 1.dp.toPx(), pathEffect = if (dashed) PathEffect.dashPathEffect(floatArrayOf(10f, 8f)) else null)
                val m = tm.measure(axisPrice(p), label.copy(color = if (filled) C.ink else color))
                val ty = (yy - m.size.height / 2f).coerceIn(0f, size.height - m.size.height)
                if (filled) drawRoundRect(color, Offset(w + 4.dp.toPx(), ty - 2f), Size(m.size.width + 10.dp.toPx(), m.size.height + 4f), CornerRadius(8f))
                if (filled || kotlin.math.abs(yy - y(last)) > m.size.height) drawText(m, topLeft = Offset(w + 9.dp.toPx(), ty))
            }
            levels.forEach { line(it.price, it.color, it.dashed, false) }
            line(last, C.gold, true, true)
        }
    }
}

private fun axisPrice(p: Double) = price(p).filter { it.code < 0x2000 }

@Composable
fun LineChart(values: List<Double>, modifier: Modifier = Modifier, height: Dp = 130.dp, base: Double? = null) {
    val tm: TextMeasurer = rememberTextMeasurer()
    val label = MaterialTheme.typography.labelSmall.copy(color = C.dim)
    CompositionLocalProvider(LocalLayoutDirection provides LayoutDirection.Ltr) {
        Canvas(modifier.fillMaxWidth().height(height).semantics { contentDescription = "equity from ${values.firstOrNull()} to ${values.lastOrNull()}" }) {
            if (values.size < 2) return@Canvas
            val hi = values.max().coerceAtLeast(base ?: -1e18); val lo = values.min().coerceAtMost(base ?: 1e18)
            val r = (hi - lo).takeIf { it > 0 } ?: 1.0
            val w = size.width - 62.dp.toPx()
            fun pt(i: Int) = Offset(w * i / (values.size - 1), (size.height * .06f + size.height * .88f * ((hi - values[i]) / r)).toFloat())
            val p = Path().apply { moveTo(pt(0).x, pt(0).y); for (i in 1 until values.size) lineTo(pt(i).x, pt(i).y) }
            val fill = Path().apply { addPath(p); lineTo(w, size.height); lineTo(0f, size.height); close() }
            val col = if (values.last() >= (base ?: values.first())) C.up else C.down
            drawPath(fill, Brush.verticalGradient(listOf(col.copy(alpha = .22f), Color.Transparent)))
            base?.let { val y = (size.height * .06f + size.height * .88f * ((hi - it) / r)).toFloat(); drawLine(C.dim, Offset(0f, y), Offset(w, y), 1f, pathEffect = PathEffect.dashPathEffect(floatArrayOf(8f, 8f))) }
            drawPath(p, col, style = Stroke(2.dp.toPx()))
            listOf(hi to 0f, lo to size.height - 16.dp.toPx()).forEach { (v, y) -> drawText(tm.measure(axisPrice(v), label), topLeft = Offset(w + 8.dp.toPx(), y)) }
        }
    }
}
