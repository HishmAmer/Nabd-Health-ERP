def test_money_uses_dot_decimal_in_arabic():
    from django.utils import translation

    from apps.core.templatetags.nabd import money

    with translation.override("ar"):
        assert money("1234.5") == "1,234.50"
    with translation.override("en"):
        assert money("1234.5") == "1,234.50"
