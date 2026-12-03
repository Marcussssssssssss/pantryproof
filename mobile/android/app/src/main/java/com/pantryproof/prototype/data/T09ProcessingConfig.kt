package com.pantryproof.prototype.data

import com.pantryproof.prototype.BuildConfig
import java.net.InetAddress

/** The companion credential is process-local and can be reused for explicit submissions. */
internal object T09ProcessingConfig {
    const val HOST = BuildConfig.T09_HOST
    const val PORT = 8765
    val usesUsbCompanion = HOST == "127.0.0.1"
    private val bearerSyntax = Regex("[0-9a-f]{64}")
    private var pending: Session? = null

    fun isCapable(packageName: String) = packageName == "com.pantryproof.prototype.t09live"

    class Session internal constructor(val scheme: String, val host: String, val port: Int, credential: String) {
        init {
            require(scheme == "http" && host == HOST && port == PORT) { "Unapproved T09 development origin." }
            require(bearerSyntax.matches(credential)) { "Invalid Bearer credential." }
        }

        @Volatile
        private var token: String? = credential

        fun credential(): String? = token

        fun address(): InetAddress = InetAddress.getByAddress(when (host) {
            "127.0.0.1" -> byteArrayOf(127, 0, 0, 1)
            "10.0.2.2" -> byteArrayOf(10, 0, 2, 2)
            else -> error("Unapproved T09 development origin.")
        })

        fun clear() { token = null }
    }

    @Synchronized
    fun configure(scheme: String, host: String, port: Int, bearer: String) {
        val next = Session(scheme, host, port, bearer)
        pending?.clear()
        pending = next
    }

    @Synchronized
    fun isConfigured(): Boolean = pending?.credential() != null

    @Synchronized
    fun current(): Session? = pending?.takeIf { it.credential() != null }

    @Synchronized
    fun take(): Session? = pending.also { pending = null }

    @Synchronized
    fun clear() { take()?.clear() }
}
