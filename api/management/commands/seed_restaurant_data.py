from django.core.management.base import BaseCommand
from api.models import Category, RestaurantInfo
from api.views import PRESET_FOOD_CATALOG


class Command(BaseCommand):
    help = "Idempotently populates BookMyOrder menu dishes (with individual images) and RestaurantInfo into TiDB."

    def handle(self, *args, **options):
        created_count = 0
        updated_img_count = 0

        for dish_data in PRESET_FOOD_CATALOG:
            obj, created = Category.objects.get_or_create(
                name=dish_data["name"],
                defaults={
                    "price": dish_data["price"],
                    "img": dish_data["default_img"],
                    "food_category": dish_data["food_category"],
                    "is_veg": dish_data["is_veg"],
                    "ingredients": dish_data["ingredients"],
                    "description": dish_data["description"],
                    "is_available": True,
                    "prep_time_mins": dish_data["prep_time_mins"],
                },
            )
            if created:
                created_count += 1
            elif not obj.img:
                obj.img = dish_data["default_img"]
                obj.save(update_fields=["img"])
                updated_img_count += 1

        RestaurantInfo.objects.get_or_create(
            name="BookMyOrder",
            defaults={
                "opening_time": "10:00 AM",
                "closing_time": "11:00 PM",
                "active_offers": "Free delivery on orders ₹500+ • Fresh South & North Indian specialties",
                "contact_phone": "+91 9876543210",
            },
        )

        self.stdout.write(
            self.style.SUCCESS(
                f"Seed complete: {created_count} new dish(es) created, {updated_img_count} image(s) linked, total dishes in TiDB = {Category.objects.count()}."
            )
        )
