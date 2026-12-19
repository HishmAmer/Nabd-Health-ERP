# Built-in texts used when no template has been customised in the admin.
DEFAULT_TEMPLATES = {
    "appointment_booked": {
        "ar": "تم حجز موعدك مع {{ doctor }} في {{ clinic }} يوم {{ date }} الساعة {{ time }}. رقم الحجز {{ number }}.",
        "en": "Your appointment with {{ doctor }} at {{ clinic }} is booked for {{ date }} at {{ time }}. Ref {{ number }}.",
    },
    "appointment_reminder_24h": {
        "ar": "تذكير: موعدك غدًا مع {{ doctor }} الساعة {{ time }} في {{ clinic }}.",
        "en": "Reminder: your appointment with {{ doctor }} is tomorrow at {{ time }} in {{ clinic }}.",
    },
    "appointment_reminder_2h": {
        "ar": "موعدك مع {{ doctor }} بعد ساعتين ({{ time }}). نرجو الحضور قبل الموعد بـ 15 دقيقة.",
        "en": "Your appointment with {{ doctor }} is in two hours ({{ time }}). Please arrive 15 minutes early.",
    },
    "appointment_cancelled": {
        "ar": "تم إلغاء موعدك رقم {{ number }}. للحجز من جديد تواصل معنا أو استخدم بوابة المريض.",
        "en": "Appointment {{ number }} was cancelled. Book again through the patient portal or call us.",
    },
    "lab_result_ready": {
        "ar": "نتيجة تحاليلك ({{ number }}) جاهزة. يمكنك الاطلاع عليها من بوابة المريض.",
        "en": "Your lab results ({{ number }}) are ready. View them in the patient portal.",
    },
    "radiology_report_ready": {
        "ar": "تقرير الأشعة ({{ number }}) جاهز. يمكنك الاطلاع عليه من بوابة المريض.",
        "en": "Your imaging report ({{ number }}) is ready. View it in the patient portal.",
    },
    "portal_otp": {
        "ar": "رمز الدخول إلى بوابة نبض: {{ code }}. صالح لمدة 5 دقائق.",
        "en": "Your Nabd portal code is {{ code }}. Valid for 5 minutes.",
    },
    "invoice_issued": {
        "ar": "فاتورة رقم {{ number }} بمبلغ {{ total }}. شكرًا لزيارتكم.",
        "en": "Invoice {{ number }} for {{ total }}. Thank you for your visit.",
    },
}
