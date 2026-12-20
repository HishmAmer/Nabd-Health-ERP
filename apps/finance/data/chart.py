"""Default chart of accounts for a Saudi medical complex. (code, Arabic, English, type, system key)."""

CHART = [
    ("1", "الأصول", "Assets", "asset", None),
    ("11", "الأصول المتداولة", "Current assets", "asset", None),
    ("1101", "النقدية", "Cash", "asset", None),
    ("110101", "الصندوق الرئيسي", "Main cash", "asset", "CASH"),
    ("110102", "البنك", "Bank", "asset", "BANK"),
    ("110103", "تحصيلات الشبكة (مدى)", "Card settlements (mada)", "asset", "CARD"),
    ("110104", "المحافظ الرقمية", "Digital wallets", "asset", "WALLET"),
    ("1102", "الذمم المدينة", "Receivables", "asset", None),
    ("110201", "ذمم المرضى", "Patient receivables", "asset", "AR_PATIENTS"),
    ("110202", "ذمم شركات التأمين", "Insurance receivables", "asset", "AR_INSURANCE"),
    ("1103", "المخزون", "Inventory", "asset", None),
    ("110301", "مخزون الأدوية والمستلزمات", "Drugs and supplies", "asset", "INVENTORY"),
    ("1104", "ضريبة القيمة المضافة", "VAT receivable", "asset", None),
    ("110401", "ضريبة المدخلات", "Input VAT", "asset", "VAT_INPUT"),
    ("12", "الأصول الثابتة", "Fixed assets", "asset", None),
    ("1201", "الأجهزة الطبية", "Medical equipment", "asset", "FIXED_ASSETS"),
    ("1202", "الأثاث والتجهيزات", "Furniture and fittings", "asset", None),
    ("1203", "مجمع الإهلاك", "Accumulated depreciation", "asset", "ACC_DEPRECIATION"),
    ("2", "الخصوم", "Liabilities", "liability", None),
    ("21", "الخصوم المتداولة", "Current liabilities", "liability", None),
    ("2101", "الموردون", "Suppliers", "liability", "AP"),
    ("2102", "بضاعة مستلمة لم تُفوتر", "Goods received not invoiced", "liability", "GRNI"),
    ("2103", "ضريبة المخرجات", "Output VAT", "liability", "VAT_OUTPUT"),
    ("2104", "رواتب مستحقة", "Salaries payable", "liability", "SALARIES_PAYABLE"),
    ("2105", "التأمينات الاجتماعية المستحقة", "GOSI payable", "liability", "GOSI_PAYABLE"),
    ("2106", "عمولات الأطباء المستحقة", "Doctor commissions payable", "liability", "COMMISSION_PAYABLE"),
    ("3", "حقوق الملكية", "Equity", "equity", None),
    ("31", "رأس المال", "Capital", "equity", "CAPITAL"),
    ("32", "الأرباح المبقاة", "Retained earnings", "equity", "RETAINED_EARNINGS"),
    ("4", "الإيرادات", "Revenue", "revenue", None),
    ("41", "إيرادات الخدمات الطبية", "Medical services revenue", "revenue", None),
    ("4101", "إيرادات الكشوفات", "Consultation revenue", "revenue", "REV_CONSULTATION"),
    ("4102", "إيرادات الإجراءات", "Procedure revenue", "revenue", "REV_PROCEDURE"),
    ("4103", "إيرادات المختبر", "Laboratory revenue", "revenue", "REV_LAB"),
    ("4104", "إيرادات الأشعة", "Radiology revenue", "revenue", "REV_RADIOLOGY"),
    ("4105", "إيرادات الصيدلية", "Pharmacy revenue", "revenue", "REV_PHARMACY"),
    ("4106", "إيرادات أخرى", "Other revenue", "revenue", "REV_OTHER"),
    ("4107", "أرباح وخسائر استبعاد الأصول", "Gain or loss on asset disposal", "revenue", "ASSET_DISPOSAL"),
    ("42", "الخصومات والمردودات", "Discounts and returns", "revenue", None),
    ("4201", "خصومات مسموح بها", "Discounts allowed", "revenue", "DISCOUNTS"),
    ("4202", "مردودات ومرتجعات", "Refunds and returns", "revenue", "SALES_RETURNS"),
    ("5", "المصروفات", "Expenses", "expense", None),
    ("51", "تكلفة الخدمات", "Cost of services", "expense", None),
    ("5101", "تكلفة الأدوية المصروفة", "Cost of drugs dispensed", "expense", "COGS"),
    ("5102", "فروقات الجرد", "Stock count differences", "expense", "INVENTORY_ADJ"),
    ("52", "المصروفات الإدارية", "Operating expenses", "expense", None),
    ("5201", "الرواتب والأجور", "Salaries and wages", "expense", "SALARIES"),
    ("5202", "التأمينات الاجتماعية", "GOSI expense", "expense", "GOSI_EXPENSE"),
    ("5203", "عمولات الأطباء", "Doctor commissions", "expense", "COMMISSIONS"),
    ("5204", "الإيجارات", "Rent", "expense", None),
    ("5205", "الكهرباء والمياه", "Utilities", "expense", None),
    ("5206", "الصيانة", "Maintenance", "expense", "MAINTENANCE"),
    ("5207", "الإهلاك", "Depreciation", "expense", "DEPRECIATION"),
    ("5208", "مطالبات تأمين مرفوضة", "Rejected insurance claims", "expense", "CLAIM_REJECTIONS"),
    ("5209", "عجز وزيادة الصندوق", "Cash over and short", "expense", "CASH_OVER_SHORT"),
    ("5210", "مصروفات متنوعة", "Sundry expenses", "expense", None),
]


def load_chart(Account):
    by_code = {}
    for code, ar, en, kind, key in CHART:
        parent = next((by_code[code[:n]] for n in (4, 2, 1) if n < len(code) and code[:n] in by_code), None)
        has_children = any(c != code and c.startswith(code) for c, *_ in CHART)
        acc, _ = Account.objects.update_or_create(
            code=code,
            defaults={
                "name_ar": ar,
                "name_en": en,
                "type": kind,
                "parent": parent,
                "is_postable": not has_children,
                "system_key": key,
            },
        )
        by_code[code] = acc
    return len(by_code)
