import shutil
import tempfile
from datetime import timedelta
from io import BytesIO
from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from .models import (
    Cart,
    Category,
    DishIngredient,
    Ingredient,
    Order,
    OrderItem,
    RestaurantInfo,
    StockLog,
    User,
)


def _create_test_image(name="test_dish.jpg"):
    buffer = BytesIO()
    image = Image.new("RGB", (20, 20), color=(220, 60, 40))
    image.save(buffer, format="JPEG")
    buffer.seek(0)
    return SimpleUploadedFile(name, buffer.read(), content_type="image/jpeg")


TEMP_MEDIA_ROOT = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=TEMP_MEDIA_ROOT)
class ExistingAPIRegressionTests(APITestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TEMP_MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.user_data = {
            "full_name": "Test Customer",
            "email": "customer@example.com",
            "contact": "9876543210",
            "password": "StrongPassword123!",
        }
        self.admin = User.objects.create_superuser(
            email="admin@example.com",
            full_name="Admin User",
            contact="9999999999",
            password="AdminPassword123!",
        )
        self.dish = Category.objects.create(
            name="Chicken Biryani",
            price="249.00",
            img=_create_test_image("biryani.jpg"),
            food_category="Biryani",
            is_veg=False,
            ingredients="Basmati rice, chicken, spices",
        )
        self.veg_dish = Category.objects.create(
            name="Veg Manchurian",
            price="169.00",
            img=_create_test_image("manchurian.jpg"),
            food_category="Starters",
            is_veg=True,
            ingredients="Cabbage, carrot, soy sauce, garlic",
        )

    def test_register_login_logout_token_auth(self):
        reg_res = self.client.post("/api/register/", self.user_data, format="json")
        self.assertEqual(reg_res.status_code, status.HTTP_201_CREATED)
        self.assertIn("token", reg_res.data)
        self.assertEqual(reg_res.data["user"]["email"], self.user_data["email"])

        login_res = self.client.post(
            "/api/login/",
            {"email": self.user_data["email"], "password": self.user_data["password"]},
            format="json",
        )
        self.assertEqual(login_res.status_code, status.HTTP_200_OK)
        token = login_res.data["token"]
        self.assertTrue(token)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        logout_res = self.client.post("/api/logout/")
        self.assertEqual(logout_res.status_code, status.HTTP_200_OK)

        # Token should no longer authenticate after logout
        cart_res = self.client.get("/api/viewcart/")
        self.assertEqual(cart_res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_menu_list_upload_and_filter(self):
        list_res = self.client.get("/api/categories/")
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_res.data), 2)
        self.assertTrue(list_res.data[0]["img"])

        # Unauthenticated upload must be rejected
        unauth_upload = self.client.post(
            "/api/categories/",
            {"name": "Mutton Biryani", "price": "320"},
            format="multipart",
        )
        self.assertEqual(unauth_upload.status_code, status.HTTP_401_UNAUTHORIZED)

        # Admin can upload new dish
        admin_login = self.client.post(
            "/api/login/",
            {"email": "admin@example.com", "password": "AdminPassword123!"},
            format="json",
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {admin_login.data['token']}")

        upload_res = self.client.post(
            "/api/categories/",
            {
                "name": "Mutton Biryani",
                "price": "320",
                "img": _create_test_image("mutton.jpg"),
            },
            format="multipart",
        )
        self.assertEqual(upload_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(upload_res.data["name"], "Mutton Biryani")
        self.assertTrue(upload_res.data["img"])

        filter_res = self.client.get("/api/product/?price_max=200")
        self.assertEqual(filter_res.status_code, status.HTTP_200_OK)
        self.assertEqual([item["name"] for item in filter_res.data], ["Veg Manchurian"])

        search_res = self.client.get("/api/product/?name=biryani")
        self.assertEqual(search_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(search_res.data), 2)

    def test_admin_food_presets_bulk_edit_delete_and_duplicates(self):
        # Non-admin customer cannot access presets or bulk create
        self.client.post("/api/register/", self.user_data, format="json")
        cust_login = self.client.post(
            "/api/login/",
            {"email": self.user_data["email"], "password": self.user_data["password"]},
            format="json",
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {cust_login.data['token']}")
        self.assertEqual(self.client.get("/api/categories/presets/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.post("/api/categories/bulk/", {"items": [{"name": "Idli", "price": 60}]}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Admin login
        admin_login = self.client.post(
            "/api/login/",
            {"email": "admin@example.com", "password": "AdminPassword123!"},
            format="json",
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {admin_login.data['token']}")

        presets_res = self.client.get("/api/categories/presets/")
        self.assertEqual(presets_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(presets_res.data["presets"]), 24)

        bulk_res = self.client.post(
            "/api/categories/bulk/",
            {
                "items": [
                    {"name": "Idli", "price": "65.00", "food_category": "South Indian", "is_veg": True},
                    {"name": "Masala Dosa", "price": "115.00", "food_category": "South Indian", "is_veg": True},
                ]
            },
            format="json",
        )
        self.assertEqual(bulk_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(bulk_res.data["created_count"], 2)
        idli_id = bulk_res.data["created_items"][0]["id"]

        # Duplicate blocked
        dup_res = self.client.post(
            "/api/categories/",
            {"name": "idli", "price": "65.00"},
            format="json",
        )
        self.assertEqual(dup_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Edit
        edit_res = self.client.patch(
            f"/api/categories/{idli_id}/",
            {"name": "Ghee Idli", "price": "75.00"},
            format="json",
        )
        self.assertEqual(edit_res.status_code, status.HTTP_200_OK)
        self.assertEqual(edit_res.data["name"], "Ghee Idli")

        # Delete
        del_res = self.client.delete(f"/api/categories/{idli_id}/")
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)

    def test_cart_address_and_order_flow(self):
        reg_res = self.client.post("/api/register/", self.user_data, format="json")
        token = reg_res.data["token"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token}")

        # Add two items to cart
        add_res = self.client.post(
            "/api/viewcart/",
            {"category": self.dish.id, "quantity": 2},
            format="json",
        )
        self.assertEqual(add_res.status_code, status.HTTP_201_CREATED)

        add_veg_res = self.client.post(
            "/api/viewcart/",
            {"category": self.veg_dish.id, "quantity": 1},
            format="json",
        )
        self.assertEqual(add_veg_res.status_code, status.HTTP_201_CREATED)

        # Add same dish again increments quantity
        add_again_res = self.client.post(
            "/api/viewcart/",
            {"category": self.dish.id, "quantity": 1},
            format="json",
        )
        self.assertEqual(add_again_res.status_code, status.HTTP_201_CREATED)

        cart_res = self.client.get("/api/viewcart/")
        self.assertEqual(cart_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(cart_res.data), 2)

        dish_cart_item = next(c for c in cart_res.data if c["category"]["id"] == self.dish.id)
        veg_cart_item = next(c for c in cart_res.data if c["category"]["id"] == self.veg_dish.id)
        self.assertEqual(dish_cart_item["quantity"], 3)

        # Update cart
        upd_res = self.client.put(
            f"/api/updatecart/{dish_cart_item['id']}/",
            {"quantity": 2},
            format="json",
        )
        self.assertEqual(upd_res.status_code, status.HTTP_200_OK)
        self.assertEqual(upd_res.data["quantity"], 2)

        # Delete second cart item
        del_res = self.client.delete(f"/api/deletecart/{veg_cart_item['id']}/")
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)

        # Add & get address
        addr_res = self.client.post(
            "/api/address/",
            {
                "full_name": "Test Customer",
                "phone_number": "9876543210",
                "house_no": "12A",
                "street": "MG Road",
                "city": "Hyderabad",
                "state": "Telangana",
                "pincode": "500001",
                "country": "India",
                "address_type": "home",
                "is_default": True,
            },
            format="json",
        )
        self.assertEqual(addr_res.status_code, status.HTTP_201_CREATED)
        addr_id = addr_res.data["id"]

        get_addr_res = self.client.get("/api/get_addresses/")
        self.assertEqual(get_addr_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(get_addr_res.data), 1)

        # Place order
        order_res = self.client.post(
            "/api/Order/",
            {"payment_method": "phonepe", "address": addr_id},
            format="json",
        )
        self.assertEqual(order_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(order_res.data["total"], 498)
        self.assertEqual(order_res.data["payment_method"], "phonepe")
        self.assertEqual(order_res.data["status"], "Confirmed")
        self.assertEqual(len(order_res.data["items"]), 1)

        # Cart is cleared after order
        self.assertEqual(Cart.objects.count(), 0)

        # Customer can view their order history
        orders_list = self.client.get("/api/Order/")
        self.assertEqual(orders_list.status_code, status.HTTP_200_OK)
        self.assertEqual(len(orders_list.data), 1)

        # Customer cannot access admin endpoints
        self.assertEqual(self.client.get("/api/allorders/").status_code, 403)
        self.assertEqual(self.client.get("/api/dayprofits/").status_code, 403)
        self.assertEqual(self.client.get("/api/weekprofits/").status_code, 403)
        self.assertEqual(self.client.get("/api/monthprofits/").status_code, 403)

        # Admin login & analytics verification
        admin_login = self.client.post(
            "/api/login/",
            {"email": "admin@example.com", "password": "AdminPassword123!"},
            format="json",
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {admin_login.data['token']}")

        all_orders_res = self.client.get("/api/allorders/")
        self.assertEqual(all_orders_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(all_orders_res.data), 1)

        today_str = timezone.now().date().strftime("%Y-%m-%d")
        iso_year, iso_week, _ = timezone.now().date().isocalendar()
        week_str = f"{iso_year}-W{iso_week:02d}"
        month_str = timezone.now().date().strftime("%Y-%m")

        self.assertEqual(self.client.get(f"/api/orders-by-day/{today_str}/").status_code, 200)
        self.assertEqual(self.client.get(f"/api/orders-by-week/{week_str}/").status_code, 200)
        self.assertEqual(self.client.get(f"/api/orders-by-month/{month_str}/").status_code, 200)
        self.assertEqual(self.client.get("/api/weekprofits/").status_code, 200)
        self.assertEqual(self.client.get("/api/monthprofits/").status_code, 200)

        day_res = self.client.get("/api/dayprofits/")
        self.assertEqual(day_res.status_code, 200)
        self.assertEqual(len(day_res.data), 1)


@override_settings(MEDIA_ROOT=TEMP_MEDIA_ROOT)
class AIRecommendationAPITests(APITestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            email="foodie@example.com",
            full_name="Aarav Sharma",
            contact="9876500001",
            password="Password123!",
        )
        self.peer = User.objects.create_user(
            email="peer@example.com",
            full_name="Priya Nair",
            contact="9876500002",
            password="Password123!",
        )
        self.chicken_biryani = Category.objects.create(
            name="Chicken Biryani",
            price="249.00",
            img=_create_test_image("cb.jpg"),
            food_category="Biryani",
            is_veg=False,
            ingredients="Basmati rice, chicken, saffron, spicy biryani masala",
            description="Hyderabadi chicken dum biryani",
        )
        self.mutton_biryani = Category.objects.create(
            name="Mutton Biryani",
            price="329.00",
            img=_create_test_image("mb.jpg"),
            food_category="Biryani",
            is_veg=False,
            ingredients="Basmati rice, mutton, saffron, spicy biryani masala",
            description="Slow cooked mutton dum biryani",
        )
        self.veg_manchurian = Category.objects.create(
            name="Veg Manchurian",
            price="159.00",
            img=_create_test_image("vm.jpg"),
            food_category="Starters",
            is_veg=True,
            ingredients="Cabbage, carrot, soy sauce, garlic",
            description="Crispy veg starter",
        )
        self.paneer_tikka = Category.objects.create(
            name="Paneer Tikka",
            price="219.00",
            img=_create_test_image("pt.jpg"),
            food_category="Starters",
            is_veg=True,
            ingredients="Paneer, yogurt, spices, capsicum",
            description="Grilled smoky cottage cheese starter",
        )

    def test_personalized_recommendations_from_order_history(self):
        # Real order history: customer ordered Chicken Biryani
        order = Order.objects.create(user=self.customer, total=249)
        OrderItem.objects.create(order=order, category=self.chicken_biryani, quantity=2)

        # Peer ordered Chicken Biryani + Mutton Biryani (real co-occurrence)
        peer_order = Order.objects.create(user=self.peer, total=578)
        OrderItem.objects.create(order=peer_order, category=self.chicken_biryani, quantity=1)
        OrderItem.objects.create(order=peer_order, category=self.mutton_biryani, quantity=1)

        login_res = self.client.post(
            "/api/login/",
            {"email": "foodie@example.com", "password": "Password123!"},
            format="json",
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {login_res.data['token']}")

        res = self.client.get("/api/recommendations/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertTrue(res.data["personalized"])
        self.assertEqual(res.data["based_on_orders_count"], 1)
        rec_names = [r["dish"]["name"] for r in res.data["recommendations"]]
        # Mutton Biryani and Chicken Biryani should rank ahead of unrelated starters
        self.assertIn("Mutton Biryani", rec_names[:2])
        self.assertIn("Chicken Biryani", rec_names[:2])
        # Real popular dishes reflect actual OrderItem counts
        self.assertEqual(res.data["popular_dishes"][0]["dish"]["name"], "Chicken Biryani")
        self.assertEqual(res.data["popular_dishes"][0]["order_count"], 3)

    def test_user_preferences_and_budget_filtering(self):
        # Unauthenticated preference endpoint rejects access
        self.assertEqual(self.client.get("/api/preferences/").status_code, status.HTTP_401_UNAUTHORIZED)

        login_res = self.client.post(
            "/api/login/",
            {"email": "foodie@example.com", "password": "Password123!"},
            format="json",
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {login_res.data['token']}")

        pref_res = self.client.put(
            "/api/preferences/",
            {
                "dietary_preference": "veg",
                "favorite_categories": ["Starters"],
                "spice_level": "medium",
                "max_budget": "180.00",
            },
            format="json",
        )
        self.assertEqual(pref_res.status_code, status.HTTP_200_OK)
        self.assertEqual(pref_res.data["dietary_preference"], "veg")

        rec_res = self.client.get("/api/recommendations/")
        self.assertEqual(rec_res.status_code, status.HTTP_200_OK)
        rec_names = [r["dish"]["name"] for r in rec_res.data["recommendations"]]
        self.assertEqual(rec_names, ["Veg Manchurian"])

    def test_similar_dishes_endpoint(self):
        res = self.client.get(f"/api/recommendations/similar/{self.chicken_biryani.id}/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["dish"]["name"], "Chicken Biryani")
        similar_names = [s["dish"]["name"] for s in res.data["similar_dishes"]]
        self.assertEqual(similar_names[0], "Mutton Biryani")

        missing_res = self.client.get("/api/recommendations/similar/99999/")
        self.assertEqual(missing_res.status_code, status.HTTP_404_NOT_FOUND)


@override_settings(MEDIA_ROOT=TEMP_MEDIA_ROOT)
class AIChatbotAPITests(APITestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(
            email="usera@example.com",
            full_name="User A",
            contact="9876500010",
            password="Password123!",
        )
        self.user_b = User.objects.create_user(
            email="userb@example.com",
            full_name="User B",
            contact="9876500020",
            password="Password123!",
        )
        self.biryani = Category.objects.create(
            name="Chicken Biryani",
            price="249.00",
            img=_create_test_image("cb.jpg"),
            food_category="Biryani",
            is_veg=False,
            ingredients="Basmati rice, chicken, saffron, mint",
            description="Hyderabadi chicken biryani",
        )
        self.manchurian = Category.objects.create(
            name="Veg Manchurian",
            price="159.00",
            img=_create_test_image("vm.jpg"),
            food_category="Starters",
            is_veg=True,
            ingredients="Cabbage, carrot, soy sauce, garlic",
            description="Crispy veg starter",
        )
        RestaurantInfo.objects.create(
            name="BookMyOrder",
            opening_time="10:00 AM",
            closing_time="11:00 PM",
            active_offers="Flat 10% off above ₹499",
        )
        self.order_a = Order.objects.create(user=self.user_a, total=249, status="Preparing")
        OrderItem.objects.create(order=self.order_a, category=self.biryani, quantity=2)

        self.order_b = Order.objects.create(user=self.user_b, total=159, status="Delivered")
        OrderItem.objects.create(order=self.order_b, category=self.manchurian, quantity=1)

    def test_chatbot_menu_veg_budget_timings_ingredients_popular(self):
        # Validation on empty message
        bad_res = self.client.post("/api/chatbot/", {"message": "   "}, format="json")
        self.assertEqual(bad_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Available items
        menu_res = self.client.post(
            "/api/chatbot/", {"message": "What food items are available?"}, format="json"
        )
        self.assertEqual(menu_res.status_code, status.HTTP_200_OK)
        self.assertIn("Chicken Biryani", menu_res.data["reply"])
        self.assertIn("Veg Manchurian", menu_res.data["reply"])

        # Vegetarian dishes
        veg_res = self.client.post(
            "/api/chatbot/", {"message": "Which dishes are vegetarian?"}, format="json"
        )
        self.assertEqual(veg_res.status_code, status.HTTP_200_OK)
        self.assertIn("Veg Manchurian", veg_res.data["reply"])
        self.assertNotIn("Chicken Biryani", veg_res.data["reply"])

        # Under ₹200
        budget_res = self.client.post(
            "/api/chatbot/", {"message": "What dishes are available under ₹200?"}, format="json"
        )
        self.assertEqual(budget_res.status_code, status.HTTP_200_OK)
        self.assertIn("Veg Manchurian", budget_res.data["reply"])
        self.assertNotIn("Chicken Biryani", budget_res.data["reply"])

        # Popular dishes
        pop_res = self.client.post(
            "/api/chatbot/", {"message": "What are today's popular dishes?"}, format="json"
        )
        self.assertEqual(pop_res.status_code, status.HTTP_200_OK)
        self.assertIn("Chicken Biryani", pop_res.data["reply"])

        # Restaurant timings
        time_res = self.client.post(
            "/api/chatbot/", {"message": "What are the restaurant timings?"}, format="json"
        )
        self.assertEqual(time_res.status_code, status.HTTP_200_OK)
        self.assertIn("10:00 AM", time_res.data["reply"])
        self.assertIn("11:00 PM", time_res.data["reply"])

        # Dish ingredients
        ing_res = self.client.post(
            "/api/chatbot/",
            {"message": "What ingredients are used in Chicken Biryani?"},
            format="json",
        )
        self.assertEqual(ing_res.status_code, status.HTTP_200_OK)
        self.assertIn("Basmati rice", ing_res.data["reply"])

    def test_chatbot_order_status_privacy_protection(self):
        # Guest cannot view any orders
        guest_res = self.client.post(
            "/api/chatbot/", {"message": "What is my order status?"}, format="json"
        )
        self.assertEqual(guest_res.status_code, status.HTTP_200_OK)
        self.assertIn("log in", guest_res.data["reply"].lower())
        self.assertNotIn("Preparing", guest_res.data["reply"])

        # Authenticated User A sees ONLY their own order
        login_res = self.client.post(
            "/api/login/",
            {"email": "usera@example.com", "password": "Password123!"},
            format="json",
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {login_res.data['token']}")

        own_res = self.client.post(
            "/api/chatbot/", {"message": "What is my order status?"}, format="json"
        )
        self.assertEqual(own_res.status_code, status.HTTP_200_OK)
        self.assertIn(f"#{self.order_a.id}", own_res.data["reply"])
        self.assertIn("Preparing", own_res.data["reply"])
        self.assertNotIn(f"#{self.order_b.id}", own_res.data["reply"])

        # User A explicitly asking for User B's order ID gets no leak
        cross_res = self.client.post(
            "/api/chatbot/",
            {"message": f"What is the status of order #{self.order_b.id}?"},
            format="json",
        )
        self.assertEqual(cross_res.status_code, status.HTTP_200_OK)
        self.assertIn("couldn't find", cross_res.data["reply"].lower())
        self.assertNotIn("Delivered", cross_res.data["reply"])


@override_settings(MEDIA_ROOT=TEMP_MEDIA_ROOT)
class AdminAIAndInventoryTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            email="boss@example.com",
            full_name="Restaurant Admin",
            contact="9000000001",
            password="AdminPassword123!",
        )
        self.customer = User.objects.create_user(
            email="cust@example.com",
            full_name="Meera Patel",
            contact="9000000002",
            password="CustPassword123!",
        )
        self.biryani = Category.objects.create(
            name="Chicken Biryani",
            price="250.00",
            img=_create_test_image("bir.jpg"),
            food_category="Biryani",
            is_veg=False,
            ingredients="Basmati rice, chicken, spices",
        )

    def _auth(self, email, password):
        res = self.client.post("/api/login/", {"email": email, "password": password}, format="json")
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {res.data['token']}")

    def test_review_submission_and_sentiment_analytics(self):
        # Unauthenticated review POST rejected
        unauth = self.client.post("/api/reviews/", {"rating": 5, "comment": "Great!"}, format="json")
        self.assertEqual(unauth.status_code, status.HTTP_401_UNAUTHORIZED)

        self._auth("cust@example.com", "CustPassword123!")

        pos = self.client.post(
            "/api/reviews/",
            {"category": self.biryani.id, "rating": 5, "comment": "Delicious hot biryani and fast delivery!"},
            format="json",
        )
        self.assertEqual(pos.status_code, status.HTTP_201_CREATED)
        self.assertEqual(pos.data["sentiment_label"], "Positive")

        neg = self.client.post(
            "/api/reviews/",
            {"category": self.biryani.id, "rating": 1, "comment": "Delivery was late, food arrived cold and spilled packaging."},
            format="json",
        )
        self.assertEqual(neg.status_code, status.HTTP_201_CREATED)
        self.assertEqual(neg.data["sentiment_label"], "Negative")
        self.assertIn("Delivery Speed", neg.data["key_topics"])

        # Non-admin blocked from admin analytics
        self.assertEqual(self.client.get("/api/admin/review-analytics/").status_code, status.HTTP_403_FORBIDDEN)

        self._auth("boss@example.com", "AdminPassword123!")
        analytics = self.client.get("/api/admin/review-analytics/")
        self.assertEqual(analytics.status_code, status.HTTP_200_OK)
        self.assertEqual(analytics.data["total_reviews"], 2)
        self.assertEqual(analytics.data["sentiment_counts"]["Positive"], 1)
        self.assertEqual(analytics.data["sentiment_counts"]["Negative"], 1)
        self.assertTrue(len(analytics.data["frequent_complaints"]) >= 1)
        self.assertTrue(len(analytics.data["improvement_suggestions"]) >= 1)

    def test_sales_prediction_order_status_and_smart_inventory(self):
        # Seed 4 days of real orders
        now = timezone.now()
        for days_ago, qty in [(3, 2), (2, 3), (1, 4), (0, 5)]:
            o = Order.objects.create(user=self.customer, total=250 * qty, status="Delivered")
            Order.objects.filter(pk=o.pk).update(added_on=now - timedelta(days=days_ago))
            oi = OrderItem.objects.create(order=o, category=self.biryani, quantity=qty)
            OrderItem.objects.filter(pk=oi.pk).update(ordered_date=now - timedelta(days=days_ago))

        self._auth("boss@example.com", "AdminPassword123!")

        # Sales prediction
        sales_res = self.client.get("/api/admin/sales-prediction/")
        self.assertEqual(sales_res.status_code, status.HTTP_200_OK)
        self.assertTrue(sales_res.data["has_sufficient_data"])
        self.assertEqual(sales_res.data["kpis"]["total_orders"], 4)
        self.assertEqual(sales_res.data["kpis"]["total_revenue"], 3500.0)
        self.assertEqual(len(sales_res.data["sales_forecast"]), 7)
        self.assertEqual(sales_res.data["top_selling_dishes"][0]["name"], "Chicken Biryani")
        self.assertEqual(sales_res.data["top_selling_dishes"][0]["units_sold"], 14)

        # Create ingredient & recipe mapping
        ing_res = self.client.post(
            "/api/admin/inventory/ingredients/",
            {
                "name": "Basmati Rice",
                "unit": "g",
                "current_stock": 1000,
                "reorder_threshold": 500,
                "cost_per_unit": "0.15",
            },
            format="json",
        )
        self.assertEqual(ing_res.status_code, status.HTTP_201_CREATED)
        ing_id = ing_res.data["id"]

        rec_res = self.client.post(
            "/api/admin/inventory/recipes/",
            {"category": self.biryani.id, "ingredient": ing_id, "quantity_required": 300},
            format="json",
        )
        self.assertEqual(rec_res.status_code, status.HTTP_201_CREATED)

        # Customer places an order for 2x Chicken Biryani -> deducts 600g -> remaining 400g (Low Stock!)
        self._auth("cust@example.com", "CustPassword123!")
        self.client.post("/api/viewcart/", {"category": self.biryani.id, "quantity": 2}, format="json")
        order_res = self.client.post("/api/Order/", {"payment_method": "upi"}, format="json")
        self.assertEqual(order_res.status_code, status.HTTP_201_CREATED)
        new_order_id = order_res.data["id"]

        ing_obj = Ingredient.objects.get(pk=ing_id)
        self.assertEqual(ing_obj.current_stock, 400.0)
        self.assertTrue(StockLog.objects.filter(ingredient=ing_obj, order_id=new_order_id).exists())

        # Admin checks inventory alerts & restocks + updates order status
        self._auth("boss@example.com", "AdminPassword123!")
        inv_res = self.client.get("/api/admin/inventory/")
        self.assertEqual(inv_res.status_code, status.HTTP_200_OK)
        self.assertEqual(inv_res.data["low_stock_count"], 1)
        self.assertEqual(inv_res.data["alerts"][0]["status"], "Low Stock")

        restock_res = self.client.post(
            f"/api/admin/inventory/ingredients/{ing_id}/restock/",
            {"quantity": 2000, "reason": "Weekly supplier restock"},
            format="json",
        )
        self.assertEqual(restock_res.status_code, status.HTTP_200_OK)
        self.assertEqual(restock_res.data["current_stock"], 2400.0)

        status_res = self.client.patch(
            f"/api/admin/orders/{new_order_id}/status/",
            {"status": "Out for Delivery"},
            format="json",
        )
        self.assertEqual(status_res.status_code, status.HTTP_200_OK)
        self.assertEqual(status_res.data["status"], "Out for Delivery")


