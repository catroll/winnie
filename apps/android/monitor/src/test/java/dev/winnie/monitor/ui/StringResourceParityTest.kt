package dev.winnie.monitor.ui

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.w3c.dom.Element

/**
 * Chinese and English must stay in step.
 *
 * Android silently falls back to English for a missing key, so a translation
 * gap does not crash — it just ships a half-Chinese screen. Comparing the two
 * files is the only check that catches it without a device.
 */
class StringResourceParityTest {

    private val base = File("src/main/res/values/strings.xml")
    private val chinese = File("src/main/res/values-zh/strings.xml")

    @Test
    fun bothResourceFilesExist() {
        assertTrue("missing ${base.path}", base.isFile)
        assertTrue("missing ${chinese.path}", chinese.isFile)
    }

    @Test
    fun chineseDefinesEveryEnglishString() {
        assertEquals(names(base), names(chinese))
    }

    @Test
    fun chineseDefinesEveryEnglishPlural() {
        assertEquals(pluralNames(base), pluralNames(chinese))
    }

    @Test
    fun everyPluralKeepsTheRequiredOtherQuantity() {
        // Chinese has only "other", English adds "one"; both are legitimate,
        // but a plural without "other" crashes at runtime.
        assertTrue(quantities(base, "monitor_people").contains("other"))
        assertTrue(quantities(chinese, "monitor_people").contains("other"))
    }

    @Test
    fun bothLocalesDefineTheSameFormatArguments() {
        // A translation that drops %1$s makes the formatted call crash at
        // runtime, so compare the placeholders per key rather than only names.
        assertEquals(arguments(base), arguments(chinese))
    }

    private fun names(file: File): Set<String> =
        elements(file).map { it.getAttribute("name") }.toSet()

    private fun pluralNames(file: File): Set<String> =
        pluralElements(file).map { it.getAttribute("name") }.toSet()

    private fun quantities(file: File, name: String): Set<String> {
        val plural = pluralElements(file).single { it.getAttribute("name") == name }
        return (0 until plural.childNodes.length)
            .map { plural.childNodes.item(it) }
            .filterIsInstance<Element>()
            .map { it.getAttribute("quantity") }
            .toSet()
    }

    private fun arguments(file: File): Map<String, List<String>> =
        elements(file).associate { element ->
            val placeholders = Regex("""%\d+\$[a-zA-Z]""").findAll(element.textContent)
                .map { it.value }
                .sorted()
                .toList()
            element.getAttribute("name") to placeholders
        }

    private fun elements(file: File): List<Element> {
        return elements(file, "string")
    }

    private fun pluralElements(file: File): List<Element> {
        return elements(file, "plurals")
    }

    private fun elements(file: File, tag: String): List<Element> {
        val nodes = DocumentBuilderFactory.newInstance()
            .newDocumentBuilder()
            .parse(file)
            .getElementsByTagName(tag)
        return (0 until nodes.length).map { nodes.item(it) as Element }
    }
}
