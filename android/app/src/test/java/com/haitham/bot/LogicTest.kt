package com.haitham.bot

import com.haitham.bot.ui.ascii
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.security.MessageDigest

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class LogicTest {
    private val fp = "ab".repeat(32)
    private fun code(json: String) = "HB1." + java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(json.toByteArray())

    @Test fun pairingTextSurvivesCopying() {
        val c = code("""{"h":"1.2.3.4","p":9555,"f":"$fp","c":"xyz"}""")
        val p = PairCode.parse("  \n" + c.chunked(30).joinToString("\n") + " ")!!
        assertEquals(listOf("1.2.3.4", 9555, "xyz"), listOf(p.host, p.port, p.code))
        assertNull(PairCode.parse("hello")); assertNull(PairCode.parse(code("""{"h":"x","p":1,"f":"12","c":"z"}""")))
    }

    @Test fun onlyThePinnedServerIsTrusted() = runBlocking {
        val cert = HeldCertificate.Builder().commonName("haitham-bot").build()
        val srv = MockWebServer().apply { useHttps(HandshakeCertificates.Builder().heldCertificate(cert).build().sslSocketFactory(), false); start() }
        val good = MessageDigest.getInstance("SHA-256").digest(cert.certificate.encoded).joinToString("") { "%02x".format(it) }
        srv.enqueue(MockResponse().setBody("""{"ok":true}"""))
        val url = "https://${srv.hostName}:${srv.port}"
        assertNotNull(Api(url, good, "tok").call("GET", "/x"))
        assertEquals("Bearer tok", srv.takeRequest().getHeader("Authorization"))
        try { Api(url, fp, "tok").call("GET", "/x"); fail("accepted a stranger") } catch (e: ApiError) { assertEquals(0, e.status) }
        srv.enqueue(MockResponse().setResponseCode(409).setBody("""{"detail":{"ar":"سبب","en":"why"}}"""))
        try { Api(url, good, "tok").call("POST", "/x"); fail() } catch (e: ApiError) { assertTrue(e.ar == "سبب" && e.status == 409) }
        srv.shutdown()
    }

    @Test fun arabicDigitsAreAccepted() = assertEquals("12.5", ascii("١٢٫٥"))
}
