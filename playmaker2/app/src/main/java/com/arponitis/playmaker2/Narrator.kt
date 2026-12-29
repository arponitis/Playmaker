package com.arponitis.playmaker2

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.speech.tts.TextToSpeech
import android.util.Log
import java.util.Locale

/**
 * M3 spoken step narration (TextToSpeech), mutable + persisted.
 *
 * The brain generates a redacted narration line per action/terminal
 * message (brain/playmaker_brain/narration.py); this object speaks it
 * after a mirror redaction pass — defense in depth so a brain bug can
 * never make the phone say a password or OTP aloud. Typed text is
 * never included in narration by construction on both sides.
 */
object Narrator {

    private const val TAG = "PlayMaker2.TTS"
    const val KEY_NARRATION = "narration_enabled"

    // Mirrors brain/redaction.py via Policy (M4 unified redaction).
    fun redact(text: String): String = Policy.redactForSpeech(text)

    fun isEnabled(context: Context): Boolean =
        context.getSharedPreferences(AgentClient.PREFS, Context.MODE_PRIVATE)
            .getBoolean(KEY_NARRATION, true)

    fun setEnabled(context: Context, enabled: Boolean) {
        context.getSharedPreferences(AgentClient.PREFS, Context.MODE_PRIVATE)
            .edit().putBoolean(KEY_NARRATION, enabled).apply()
        if (!enabled) stop()
    }

    @Volatile private var tts: TextToSpeech? = null
    @Volatile private var ready = false
    @Volatile private var pending: String? = null

    private fun ensureInit(context: Context) {
        if (tts != null) return
        val appContext = context.applicationContext
        // TextToSpeech init is async; queue the first utterance.
        tts = TextToSpeech(appContext) { status ->
            if (status == TextToSpeech.SUCCESS) {
                tts?.language = Locale.getDefault()
                ready = true
                pending?.let { speakNow(it) }
                pending = null
            } else {
                Log.w(TAG, "TTS init failed: $status")
            }
        }
    }

    fun speak(context: Context, text: String) {
        if (text.isBlank() || !isEnabled(context)) return
        val clean = redact(text)
        Handler(Looper.getMainLooper()).post {
            ensureInit(context)
            if (ready) speakNow(clean) else pending = clean
        }
    }

    private fun speakNow(text: String) {
        // Flush: narration is a live readout, stale steps are noise.
        tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "playmaker-step")
    }

    fun stop() {
        try { tts?.stop() } catch (_: Exception) {}
        pending = null
    }

    fun shutdown() {
        stop()
        try { tts?.shutdown() } catch (_: Exception) {}
        tts = null
        ready = false
    }
}
