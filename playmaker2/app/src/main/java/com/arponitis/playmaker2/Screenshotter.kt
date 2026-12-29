package com.arponitis.playmaker2

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.Base64
import android.util.DisplayMetrics
import android.view.WindowManager
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream

/**
 * MediaProjection consent + one-shot screenshot.
 *
 * Android 14+ quirks that shape this code:
 *  - A foreground service of type mediaProjection must be running BEFORE
 *    createVirtualDisplay(), or it throws SecurityException.
 *  - Each consent token can create a VirtualDisplay only once, so every
 *    screenshot needs fresh consent. We therefore capture once and stop
 *    the projection immediately.
 *  - The user can also choose to share a single app instead of the whole
 *    screen; the resulting frame is whatever they picked.
 *
 * M3: [captureForVision] feeds the brain's Tier-2 vision fallback when
 * the accessibility tree is thin. Consent is consumed per capture, so
 * grant screen capture right before a goal that may hit a canvas /
 * WebView screen; without consent the brain falls back to tree-only.
 */
object Screenshotter {
    private var resultCode: Int = Activity.RESULT_CANCELED
    private var resultData: Intent? = null

    val hasConsent: Boolean get() = resultCode == Activity.RESULT_OK && resultData != null

    fun storeConsent(code: Int, data: Intent?) {
        resultCode = code
        resultData = data
    }

    fun clearConsent() {
        resultCode = Activity.RESULT_CANCELED
        resultData = null
    }

    /**
     * Debug capture. M4: in-memory only by default — the frame is
     * discarded after reporting dimensions unless the user enabled
     * "persist screenshots" in the app Security section, in which
     * case it lands in filesDir/screenshot-latest.png. The vision
     * path ([captureForVision]) never persists.
     */
    fun captureOnce(
        context: Context,
        promoteToMediaProjectionFgs: () -> Unit,
        callback: (String) -> Unit
    ) {
        captureBitmap(context, promoteToMediaProjectionFgs) { bitmap, message ->
            if (bitmap == null) {
                callback(message)
            } else if (!Policy.persistScreenshots(context)) {
                try {
                    callback("Screenshot captured in memory only " +
                        "(${bitmap.width}x${bitmap.height}); not saved " +
                        "(enable persist in Security to keep it)")
                } finally {
                    bitmap.recycle()
                }
            } else {
                try {
                    val file = File(context.filesDir, "screenshot-latest.png")
                    FileOutputStream(file).use {
                        bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)
                    }
                    callback("Screenshot saved: ${file.absolutePath} " +
                        "(${bitmap.width}x${bitmap.height})")
                } catch (e: Exception) {
                    callback("Screenshot failed: ${e.message}")
                } finally {
                    bitmap.recycle()
                }
            }
        }
    }

    /**
     * M3 vision fallback: capture one frame, downscale to <=1080px wide,
     * JPEG-encode, base64 for the brain's screenshot message. Callback
     * receives (base64, width, height, errorLine); base64 is null on
     * error (including no consent).
     */
    fun captureForVision(
        context: Context,
        promoteToMediaProjectionFgs: () -> Unit,
        callback: (String?, Int, Int, String) -> Unit
    ) {
        captureBitmap(context, promoteToMediaProjectionFgs) { bitmap, message ->
            if (bitmap == null) {
                callback(null, 0, 0, message)
                return@captureBitmap
            }
            try {
                val scale = minOf(1f, 1080f / bitmap.width)
                val scaled = if (scale < 1f) Bitmap.createScaledBitmap(
                    bitmap, (bitmap.width * scale).toInt(),
                    (bitmap.height * scale).toInt(), true) else bitmap
                val out = ByteArrayOutputStream()
                scaled.compress(Bitmap.CompressFormat.JPEG, 80, out)
                val b64 = Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP)
                callback(b64, scaled.width, scaled.height, "")
                if (scaled !== bitmap) scaled.recycle()
            } catch (e: Exception) {
                callback(null, 0, 0, "Vision capture encode failed: ${e.message}")
            } finally {
                bitmap.recycle()
            }
        }
    }

    /**
     * Capture one frame as a Bitmap.
     * [promoteToMediaProjectionFgs] must start/upgrade the foreground
     * service to the mediaProjection type before we create the display.
     * Callback receives (bitmap, message) on the main thread; the caller
     * owns and must recycle the bitmap. Consent is consumed either way.
     */
    private fun captureBitmap(
        context: Context,
        promoteToMediaProjectionFgs: () -> Unit,
        callback: (Bitmap?, String) -> Unit
    ) {
        if (!hasConsent) {
            callback(null, "No MediaProjection consent yet — tap " +
                "\"Grant screen capture\" first")
            return
        }
        val manager = context.getSystemService(MediaProjectionManager::class.java)
        val projection: MediaProjection = try {
            promoteToMediaProjectionFgs()
            manager.getMediaProjection(resultCode, resultData!!)
        } catch (e: Exception) {
            clearConsent()
            callback(null, "MediaProjection failed: ${e.message}")
            return
        }
        // Token is single-use on Android 14+; don't keep it around.
        clearConsent()

        val wm = context.getSystemService(WindowManager::class.java)
        val metrics = DisplayMetrics()
        @Suppress("DEPRECATION")
        wm.defaultDisplay.getRealMetrics(metrics)
        val width = metrics.widthPixels
        val height = metrics.heightPixels
        val density = metrics.densityDpi

        val reader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2)
        var display: VirtualDisplay? = null
        var done = false

        fun finish(bitmap: Bitmap?, message: String) {
            if (done) return
            done = true
            try { display?.release() } catch (_: Exception) {}
            try { reader.close() } catch (_: Exception) {}
            try { projection.stop() } catch (_: Exception) {}
            Handler(Looper.getMainLooper()).post { callback(bitmap, message) }
        }

        projection.registerCallback(object : MediaProjection.Callback() {
            override fun onStop() { /* user/system revoked; frame may never arrive */ }
        }, Handler(Looper.getMainLooper()))

        reader.setOnImageAvailableListener({ r ->
            val image = r.acquireLatestImage() ?: return@setOnImageAvailableListener
            try {
                val plane = image.planes[0]
                val rowPadding = plane.rowStride - plane.pixelStride * width
                val bitmap = Bitmap.createBitmap(
                    width + rowPadding / plane.pixelStride, height,
                    Bitmap.Config.ARGB_8888
                )
                bitmap.copyPixelsFromBuffer(plane.buffer)
                val cropped = Bitmap.createBitmap(bitmap, 0, 0, width, height)
                if (cropped !== bitmap) bitmap.recycle()
                finish(cropped, "")
            } catch (e: Exception) {
                finish(null, "Screenshot failed: ${e.message}")
            } finally {
                image.close()
            }
        }, Handler(Looper.getMainLooper()))

        display = projection.createVirtualDisplay(
            "PlayMaker2Capture", width, height, density,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            reader.surface, null, Handler(Looper.getMainLooper())
        )
        // Safety net so we never leak a live projection.
        Handler(Looper.getMainLooper()).postDelayed(
            { finish(null, "Screenshot timed out (no frame received)") }, 5_000
        )
        if (Build.VERSION.SDK_INT < 34) {
            // Pre-14 tokens were reusable; we still stop after one frame to
            // keep behavior identical across versions.
        }
    }
}
