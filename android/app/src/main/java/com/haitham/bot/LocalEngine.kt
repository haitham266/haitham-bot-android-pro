package com.haitham.bot

import android.content.Context
import android.util.Log
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.util.TimeZone
import java.util.concurrent.Executors

/** The Python trading engine inside this app. It answers only to this app, on 127.0.0.1. */
object LocalEngine {
    private val worker = Executors.newSingleThreadExecutor()

    private fun module(c: Context) = run {
        if (!Python.isStarted()) Python.start(AndroidPlatform(c.applicationContext))
        Python.getInstance().getModule("haitham_bot.mobile")
    }

    fun start(c: Context) {
        val app = c.applicationContext
        worker.execute {
            try {
                val m = module(app)
                if (m.callAttr("alive").toBoolean()) return@execute
                val dir = app.filesDir.resolve("engine").apply { mkdirs() }.absolutePath
                val hours = TimeZone.getDefault().getOffset(System.currentTimeMillis()) / 3_600_000.0
                val j = JSONObject(m.callAttr("start", dir, hours).toString())
                Hub.scope.launch { Hub.attach(Server(j.getString("h"), j.getInt("p"), j.getString("f"), j.getString("t"))) }
            } catch (e: Throwable) {
                Log.e("LocalEngine", "start failed", e)
                Hub.scope.launch { Hub.engineFailed(e.message?.lines()?.lastOrNull { it.isNotBlank() }?.take(200) ?: e.javaClass.simpleName) }
            }
        }
    }

    fun stop() = worker.execute { runCatching { if (Python.isStarted()) Python.getInstance().getModule("haitham_bot.mobile").callAttr("stop") } }
}
