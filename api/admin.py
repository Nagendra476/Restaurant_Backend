from django.contrib import admin
from .models import (
    User,
    Category,
    Cart,
    Order,
    OrderItem,
    Address,
    Item,
    UserPreference,
    Review,
    Ingredient,
    DishIngredient,
    StockLog,
    RestaurantInfo,
)

admin.site.register(User)
admin.site.register(Category)
admin.site.register(Cart)
admin.site.register(Order)
admin.site.register(OrderItem)
admin.site.register(Address)
admin.site.register(Item)
admin.site.register(UserPreference)
admin.site.register(Review)
admin.site.register(Ingredient)
admin.site.register(DishIngredient)
admin.site.register(StockLog)
admin.site.register(RestaurantInfo)
