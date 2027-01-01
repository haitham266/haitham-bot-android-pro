package com.haitham.bot

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.net.wifi.WifiManager
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat

object Alerts {
    private const val TRADES = "trades"
    private const val URGENT = "urgent"
    const val SERVICE = "service"

    fun channels(c: Context) {
        val nm = c.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(TRADES, Hub.t("الصفقات", "Trades"), NotificationManager.IMPORTANCE_DEFAULT))
        nm.createNotificationChannel(NotificationChannel(URGENT, Hub.t("تنبيهات مهمة", "Important alerts"), NotificationManager.IMPORTANCE_HIGH))
        nm.createNotificationChannel(NotificationChannel(SERVICE, Hub.t("الاتصال بالسيرفر", "Server connection"), NotificationManager.IMPORTANCE_MIN))
    }

    fun open(c: Context): PendingIntent =
        PendingIntent.getActivity(c, 0, Intent(c, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)

    fun show(c: Context, id: Int, title: String, body: String, urgent: Boolean) {
        channels(c)
        val n = NotificationCompat.Builder(c, if (urgent) URGENT else TRADES).setSmallIcon(R.drawable.ic_stat).setColor(0xFFD4AF37.toInt())
            .setContentTitle(title).setContentText(body).setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(if (urgent) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE).setContentIntent(open(c)).setAutoCancel(true).build()
        runCatching { c.getSystemService(NotificationManager::class.java).notify(id, n) }
    }

    fun cancel(c: Context, id: Int) = c.getSystemService(NotificationManager::class.java).cancel(id)
}

/**
 * Server mode: keeps the phone listening for alerts; trading does not depend on it.
 * Phone mode: this service IS the bot. It hosts the engine and keeps the processor and Wi-Fi awake.
 */
class AlertService : Service() {
    private var wake: PowerManager.WakeLock? = null
    private var wifi: WifiManager.WifiLock? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        Hub.init(this)
        Alerts.channels(this)
        val n: Notification = NotificationCompat.Builder(this, Alerts.SERVICE).setSmallIcon(R.drawable.ic_stat)
            .setContentTitle(if (Hub.ui.value.local) Hub.t("محرك التداول يعمل على هذا الجوال", "The trading engine is running on this phone") else Hub.t("التنبيهات تعمل", "Alerts are on")).setContentIntent(Alerts.open(this)).setOngoing(true).build()
        val type = if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE else 0
        ServiceCompat.startForeground(this, 2, n, type)
        if (Hub.ui.value.local) { runEngine(); Hub.hold("service"); return START_STICKY }
        if (!Hub.ui.value.paired || !Hub.vault.alerts) { stopSelf(); return START_NOT_STICKY }
        Hub.hold("service")
        return START_STICKY
    }

    @Suppress("DEPRECATION")
    private fun runEngine() {
        if (wake == null) {
            wake = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "haitham:engine").apply { setReferenceCounted(false); acquire() }
            wifi = applicationContext.getSystemService(WifiManager::class.java).createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "haitham:engine").apply { setReferenceCounted(false); acquire() }
        }
        LocalEngine.start(this)
    }

    override fun onDestroy() {
        wake?.release(); wifi?.release()
        Hub.release("service")
        super.onDestroy()
    }

    companion object {
        fun start(c: Context) { runCatching { ContextCompat.startForegroundService(c, Intent(c, AlertService::class.java)) } }
        fun stop(c: Context) { c.stopService(Intent(c, AlertService::class.java)) }
    }
}

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(c: Context, i: Intent) {
        if (i.action != Intent.ACTION_BOOT_COMPLETED && i.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        Hub.init(c)
        if (Hub.ui.value.local || Hub.ui.value.paired && Hub.vault.alerts) AlertService.start(c)
    }
}
