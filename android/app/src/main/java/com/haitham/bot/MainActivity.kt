package com.haitham.bot

import android.os.Bundle
import android.os.SystemClock
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_WEAK
import androidx.biometric.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import androidx.biometric.BiometricPrompt
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import com.haitham.bot.ui.App

class MainActivity : FragmentActivity() {
    private var unlocked by mutableStateOf(false)
    private var leftAt = 0L
    private var asking = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(SystemBarStyle.dark(0), SystemBarStyle.dark(0))
        Hub.init(this)
        unlocked = savedInstanceState?.getBoolean("unlocked") == true && SystemClock.elapsedRealtime() - savedInstanceState.getLong("at") < GRACE
        if (!Hub.ui.value.paired) unlocked = true   // nothing to protect before pairing
        setContent { App(locked = !unlocked && needsLock(), onUnlock = ::unlock) }
    }

    override fun onSaveInstanceState(out: Bundle) {
        out.putBoolean("unlocked", unlocked)
        out.putLong("at", SystemClock.elapsedRealtime())
        super.onSaveInstanceState(out)
    }

    override fun onStart() {
        super.onStart()
        if (leftAt != 0L && SystemClock.elapsedRealtime() - leftAt > GRACE) unlocked = false
        Hub.hold("ui")
        if (Hub.ui.value.local || Hub.ui.value.paired && Hub.vault.alerts) AlertService.start(this)
    }

    override fun onResume() {
        super.onResume()
        if (!unlocked && needsLock()) unlock()
    }

    override fun onStop() {
        leftAt = SystemClock.elapsedRealtime()
        Hub.release("ui")
        super.onStop()
    }

    private fun canLock() = BiometricManager.from(this).canAuthenticate(BIOMETRIC_WEAK or DEVICE_CREDENTIAL) == BiometricManager.BIOMETRIC_SUCCESS
    private fun needsLock() = Hub.ui.value.paired && Hub.vault.lock && canLock()

    private fun unlock() {
        if (asking) return
        asking = true
        val cb = object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) { asking = false; unlocked = true }
            override fun onAuthenticationError(code: Int, msg: CharSequence) { asking = false }
        }
        BiometricPrompt(this, ContextCompat.getMainExecutor(this), cb).authenticate(
            BiometricPrompt.PromptInfo.Builder().setTitle(Hub.t("افتح بوت هيثم", "Unlock Haitham Bot"))
                .setAllowedAuthenticators(BIOMETRIC_WEAK or DEVICE_CREDENTIAL).build(),
        )
    }

    private companion object { const val GRACE = 60_000L }
}
