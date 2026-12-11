package dev.winnie.senses.audio

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import org.junit.Assert.assertEquals
import org.junit.Test
import org.w3c.dom.Element

class StringResourceParityTest {

    private val base = File("src/main/res/values/strings.xml")
    private val chinese = File("src/main/res/values-zh/strings.xml")

    @Test
    fun chineseDefinesEveryEnglishString() {
        assertEquals(names(base), names(chinese))
    }

    @Test
    fun bothLocalesKeepTheSamePlaceholders() {
        assertEquals(arguments(base), arguments(chinese))
    }

    private fun names(file: File): Set<String> =
        elements(file).map { it.getAttribute("name") }.toSet()

    private fun arguments(file: File): Map<String, List<String>> =
        elements(file).associate { element ->
            Regex("""%\d+\$[a-zA-Z]""").findAll(element.textContent)
                .map { it.value }
                .sorted()
                .toList()
                .let { element.getAttribute("name") to it }
        }

    private fun elements(file: File): List<Element> {
        val nodes = DocumentBuilderFactory.newInstance()
            .newDocumentBuilder()
            .parse(file)
            .getElementsByTagName("string")
        return (0 until nodes.length).map { nodes.item(it) as Element }
    }
}
