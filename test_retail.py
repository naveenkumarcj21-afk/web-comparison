import unittest

import retail


class ProductTitleTests(unittest.TestCase):
    def test_extracts_product_name_from_brand_and_attributes_alt(self):
        self.assertEqual(
            retail.image_name("Kate Spade,Deco Metallic Dot Suede Mini Crossbody Bag,Suede,Crossbody,"),
            "Deco Metallic Dot Suede Mini Crossbody Bag",
        )

    def test_ignores_generic_image_alt(self):
        self.assertEqual(retail.image_name("Product Image"), "")

    def test_extracts_slug_before_product_id(self):
        self.assertEqual(
            retail.slug_name("/products/outlet/k-as-in-kate-runner/KN185-600.html"),
            "K As In Kate Runner",
        )


if __name__ == "__main__":
    unittest.main()
