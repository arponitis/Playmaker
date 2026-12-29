package com.arponitis.playmaker2

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.util.Log
import java.util.Locale

/**
 * M3 voice push-to-talk: Android SpeechRecognizer -> goal text.
 *
 * Everything runs on the main thread (SpeechRecognizer requirement).
 * Callers handle the fallbacks: no RECORD_AUDIO permission or no
 * recognition service on the device -> typed goal in MainActivity.
 * Recognition may be on-device or via the device's speech service
 * depending on the phone; we request offline-preferred when the
 * recognizer supports it, but do not require it.
 */
object VoiceInput {

    private const val TAG = "PlayMaker2.Voice"

    @Volatile var isListening = false
        private set

    private var recognizer: SpeechRecognizer? = null

    fun isAvailable(context: Context): Boolean =
        SpeechRecognizer.isRecognitionAvailable(context)

    fun hasMicPermission(context: Context): Boolean =
        context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED

    /**
     * Start listening. Exactly one of [onResult] / [onError] fires
     * (main thread). [onPartial] receives interim transcripts.
     */
    fun start(
        context: Context,
        onPartial: (String) -> Unit = {},
        onResult: (String) -> Unit,
        onError: (String) -> Unit
    ) {
        Handler(Looper.getMainLooper()).post {
            if (!isAvailable(context)) {
                onError("No speech recognition service on this device")
                return@post
            }
            if (!hasMicPermission(context)) {
                onError("Microphone permission not granted")
                return@post
            }
            stopInternal()
            val sr = SpeechRecognizer.createSpeechRecognizer(
                context.applicationContext)
            recognizer = sr
            var finished = false
            fun finish(result: String?, error: String?) {
                if (finished) return
                finished = true
                isListening = false
                stopInternal()
                if (result != null) onResult(result) else onError(error ?: "Voice input failed")
            }
            sr.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {
                    isListening = true
                }
                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(rmsdB: Float) {}
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onEndOfSpeech() { isListening = false }
                override fun onError(error: Int) {
                    finish(null, "Speech recognition error: ${errorName(error)}")
                }
                override fun onResults(results: Bundle?) {
                    val text = results
                        ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()?.trim().orEmpty()
                    if (text.isEmpty()) finish(null, "Didn't catch that — try again")
                    else finish(text, null)
                }
                override fun onPartialResults(partialResults: Bundle?) {
                    val text = partialResults
                        ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()?.trim().orEmpty()
                    if (text.isNotEmpty()) onPartial(text)
                }
                override fun onEvent(eventType: Int, params: Bundle?) {}
            })
            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                    RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_LANGUAGE,
                    Locale.getDefault().toLanguageTag())
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
                // Prefer on-device recognition when available; the
                // recognizer ignores this if it cannot honor it.
                putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
            }
            try {
                isListening = true
                sr.startListening(intent)
            } catch (e: Exception) {
                Log.w(TAG, "startListening failed", e)
                finish(null, "Could not start listening: ${e.message}")
            }
        }
    }

    fun stop() {
        Handler(Looper.getMainLooper()).post { stopInternal() }
    }

    private fun stopInternal() {
        isListening = false
        try { recognizer?.cancel() } catch (_: Exception) {}
        try { recognizer?.destroy() } catch (_: Exception) {}
        recognizer = null
    }

    private fun errorName(error: Int): String = when (error) {
        SpeechRecognizer.ERROR_AUDIO -> "audio recording failed"
        SpeechRecognizer.ERROR_CLIENT -> "client error"
        SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS ->
            "microphone permission missing"
        SpeechRecognizer.ERROR_NETWORK -> "network error"
        SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> "network timeout"
        SpeechRecognizer.ERROR_NO_MATCH -> "no speech matched"
        SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> "recognizer busy"
        SpeechRecognizer.ERROR_SERVER -> "recognition server error"
        SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "no speech heard"
        else -> "code $error"
    }
}
