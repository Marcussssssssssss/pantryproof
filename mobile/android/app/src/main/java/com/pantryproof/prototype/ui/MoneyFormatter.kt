package com.pantryproof.prototype.ui

import java.math.BigDecimal
import java.math.RoundingMode

object MoneyFormatter {
    internal fun roundToCents(value: BigDecimal): BigDecimal = value.setScale(2, RoundingMode.HALF_UP)

    fun ringgit(value: BigDecimal): String = "RM " + roundToCents(value).toPlainString()
}
