package com.pantryproof.prototype.data

import com.pantryproof.prototype.BuildConfig
import java.net.InetAddress

internal object T09ProcessingConfig {
    const val HOST = BuildConfig.T09_HOST
    const val PORT = 8765
    private val hex256 = Regex("[0-9a-f]{64}")
    private val wifiEndpoint = Regex("https://([0-9.]+):$PORT")

    fun isCapable(packageName: String) = packageName == "com.pantryproof.prototype.t09live"

    class Session internal constructor(
        val scheme: String,
        val host: String,
        val port: Int,
        credential: String,
        val certificatePin: String? = null,
    ) {
        private val addressBytes = when (scheme) {
            "http" -> ipBytes(host).takeIf { host == HOST && certificatePin == null }
            "https" -> privateAddress(host).takeIf { certificatePin != null && hex256.matches(certificatePin) }
            else -> null
        }

        init {
            require(addressBytes != null && port == PORT && hex256.matches(credential))
        }

        @Volatile
        private var token: String? = credential

        fun credential(): String? = token
        fun address(): InetAddress = InetAddress.getByAddress(checkNotNull(addressBytes))
        fun clear() { token = null }
    }

    enum class Connection { USB, WIFI }

    class Pairing private constructor(
        private val bearer: String,
        val wifiHost: String?,
        private val wifiCertificatePin: String?,
        val active: Connection,
    ) {
        fun session() = if (active == Connection.WIFI && wifiHost != null) {
            Session("https", wifiHost, PORT, bearer, wifiCertificatePin)
        } else {
            Session("http", HOST, PORT, bearer)
        }

        fun use(connection: Connection): Pairing {
            require(connection != Connection.WIFI || wifiHost != null)
            return Pairing(bearer, wifiHost, wifiCertificatePin, connection)
        }

        fun encode() = if (wifiHost == null) bearer else "https://$wifiHost:$PORT $wifiCertificatePin $bearer"

        companion object {
            fun parse(value: String, existing: Pairing? = null): Pairing? {
                val input = value.trim()
                if (hex256.matches(input)) {
                    return existing?.takeIf { it.bearer == input }?.use(Connection.USB)
                        ?: Pairing(input, null, null, Connection.USB)
                }
                val parts = input.split(Regex("\\s+"), limit = 4)
                if (parts.size != 3 || !hex256.matches(parts[1]) || !hex256.matches(parts[2])) return null
                val host = wifiEndpoint.matchEntire(parts[0])?.groupValues?.get(1) ?: return null
                if (privateAddress(host) == null) return null
                return Pairing(parts[2], host, parts[1], Connection.WIFI)
            }
        }
    }

    private fun ipBytes(host: String): ByteArray? {
        val parts = host.split('.')
        if (parts.size != 4) return null
        return ByteArray(4) { index ->
            val segment = parts[index]
            val number = segment.toIntOrNull() ?: return null
            if (number !in 0..255 || segment != number.toString()) return null
            number.toByte()
        }
    }

    private fun privateAddress(host: String): ByteArray? {
        val bytes = ipBytes(host) ?: return null
        return bytes.takeIf { InetAddress.getByAddress(it).isSiteLocalAddress }
    }
}
