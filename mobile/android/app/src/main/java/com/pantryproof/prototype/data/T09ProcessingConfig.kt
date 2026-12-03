package com.pantryproof.prototype.data

import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket

/** Trusted, process-local enablement. The Activity separately checks the installed variant. */
internal object T09ProcessingConfig {
    const val HOST = "10.0.2.2"
    const val PORT = 8765
    private val bearerSyntax = Regex("[0-9a-f]{64}")
    private var pending: Session? = null

    fun isCapable(packageName: String) = packageName == "com.pantryproof.prototype.t09live"

    class Session internal constructor(val scheme: String, val host: String, val port: Int, credential: String) :
        ReceiptBackendSession {
        init {
            require(scheme == "http" && host == HOST && port == PORT) { "Unapproved T09 development origin." }
            require(bearerSyntax.matches(credential)) { "Invalid Bearer credential." }
        }

        @Volatile
        private var token: String? = credential

        override val authority = "$host:$port"

        override fun credential(): String? = token

        override fun connect(socket: Socket, remainingConnectMillis: () -> Int): Socket {
            val address = InetAddress.getByAddress(byteArrayOf(10, 0, 2, 2))
            socket.connect(InetSocketAddress(address, port), remainingConnectMillis())
            return socket
        }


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
