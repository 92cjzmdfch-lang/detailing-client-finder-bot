import unittest

from bot import KRASNODAR_LEADS, is_directory_or_social, lead_text


class LeadCardTests(unittest.TestCase):
    def test_directory_domains_are_not_treated_as_business_websites(self):
        self.assertTrue(is_directory_or_social("https://2gis.ru/krasnodar"))
        self.assertTrue(is_directory_or_social("https://m.vk.com/example"))
        self.assertFalse(is_directory_or_social("https://example-detailing.ru"))

    def test_card_handles_missing_external_fields(self):
        card = lead_text([{"name": "Тестовая студия"}], 0, "ТЕСТ")
        self.assertIn("Тестовая студия", card)
        self.assertIn("Адрес не указан", card)
        self.assertIn("Телефон не указан", card)
        self.assertLessEqual(len(card), 4096)

    def test_card_is_limited_to_telegram_message_size(self):
        lead = {
            "name": "Тест",
            "address": "A" * 1000,
            "phone": "1" * 300,
            "website": "https://example.com/" + "x" * 1000,
            "site_status": "Проверить вручную",
            "site_evidence": "B" * 1500,
            "note": "C" * 2000,
            "source": "https://example.com/" + "d" * 1000,
        }
        card = lead_text([lead], 0, "ТЕСТ")
        self.assertLessEqual(len(card), 4096)
        self.assertIn("Текст сокращён", card)

    def test_starter_catalog_has_expected_records(self):
        self.assertGreaterEqual(len(KRASNODAR_LEADS), 1)


if __name__ == "__main__":
    unittest.main()
