from django.db import models
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin


class UserManager(BaseUserManager):
    def create_user(self, email, full_name, contact, password=None):
        if not email:
            raise ValueError('Email is required')
        email = self.normalize_email(email)
        user = self.model(email=email, full_name=full_name, contact=contact)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, full_name, contact, password=None):
        user = self.create_user(email, full_name, contact, password)
        user.is_staff = True
        user.is_superuser = True
        user.save(using=self._db)
        return user


class User(AbstractBaseUser, PermissionsMixin):
    full_name = models.CharField(max_length=100)
    email = models.EmailField(unique=True)
    contact = models.CharField(max_length=15)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)

    objects = UserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['full_name', 'contact']

    def __str__(self):
        return self.email


class Category(models.Model):
    name = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=8, decimal_places=2)
    img = models.ImageField(upload_to='categories/', blank=True, null=True)
    food_category = models.CharField(max_length=100, default='Main Course', blank=True)
    is_veg = models.BooleanField(default=False)
    ingredients = models.TextField(blank=True, default='')
    description = models.TextField(blank=True, default='')
    is_available = models.BooleanField(default=True)
    prep_time_mins = models.PositiveIntegerField(default=20)

    def __str__(self):
        return self.name


class Cart(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    category = models.ForeignKey(Category, on_delete=models.CASCADE)
    quantity = models.PositiveIntegerField(default=1)
    added_on = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'category')
        ordering = ['-added_on']


class Address(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="Address")
    full_name = models.CharField(max_length=100)
    phone_number = models.CharField(max_length=15)

    house_no = models.CharField(max_length=100)
    street = models.CharField(max_length=200, blank=True, null=True)
    landmark = models.CharField(max_length=200, blank=True, null=True)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    pincode = models.CharField(max_length=10)
    country = models.CharField(max_length=100, default="India")

    address_type = models.CharField(
        max_length=20,
        choices=[
            ('home', 'Home'),
            ('work', 'Work'),
            ('other', 'Other'),
        ],
        default='home'
    )

    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.full_name} - {self.city} ({self.address_type})"


class Order(models.Model):
    STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Confirmed', 'Confirmed'),
        ('Preparing', 'Preparing'),
        ('Out for Delivery', 'Out for Delivery'),
        ('Delivered', 'Delivered'),
        ('Cancelled', 'Cancelled'),
    ]
    PAYMENT_STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Paid', 'Paid'),
        ('Failed', 'Failed'),
        ('Refunded', 'Refunded'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    order_number = models.CharField(max_length=32, unique=True, null=True, blank=True)
    subtotal = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    delivery_charge = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    tax = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    discount = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    total = models.IntegerField(default=0)
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='Confirmed')
    payment_method = models.CharField(max_length=50, blank=True, default='upi')
    payment_status = models.CharField(max_length=30, choices=PAYMENT_STATUS_CHOICES, default='Pending')
    razorpay_order_id = models.CharField(max_length=100, blank=True, default='')
    razorpay_payment_id = models.CharField(max_length=100, blank=True, default='')
    razorpay_signature = models.CharField(max_length=255, blank=True, default='')
    order_notes = models.TextField(blank=True, default='')
    address = models.ForeignKey(
        Address, on_delete=models.SET_NULL, null=True, blank=True, related_name='orders'
    )
    added_on = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Order {self.order_number or f'#{self.id}'} - {self.user.email} ({self.status})"


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    category = models.ForeignKey(Category, on_delete=models.CASCADE)
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    ordered_date = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.category.name} x {self.quantity}"

    @property
    def total_price(self):
        price = self.unit_price if self.unit_price is not None else self.category.price
        return self.quantity * float(price)


class Item(models.Model):
    name = models.CharField(max_length=200)
    price = models.DecimalField(max_digits=8, decimal_places=2)
    description = models.TextField(blank=True, null=True)
    category = models.ForeignKey(Category, on_delete=models.CASCADE)
    image = models.ImageField(upload_to='items/', blank=True, null=True)

    def __str__(self):
        return self.name


class UserPreference(models.Model):
    """Stores customer dietary, category, spice, and budget preferences for AI recommendations."""
    DIETARY_CHOICES = [
        ('all', 'All'),
        ('veg', 'Vegetarian'),
        ('non_veg', 'Non-Vegetarian'),
    ]
    SPICE_CHOICES = [
        ('mild', 'Mild'),
        ('medium', 'Medium'),
        ('spicy', 'Spicy'),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='preference')
    dietary_preference = models.CharField(max_length=20, choices=DIETARY_CHOICES, default='all')
    favorite_categories = models.JSONField(default=list, blank=True)
    spice_level = models.CharField(max_length=20, choices=SPICE_CHOICES, default='medium')
    max_budget = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Preferences({self.user.email})"


class Review(models.Model):
    """Customer feedback used by AI Review Sentiment Analysis."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='reviews')
    category = models.ForeignKey(
        Category, on_delete=models.CASCADE, related_name='reviews', null=True, blank=True
    )
    order = models.ForeignKey(
        Order, on_delete=models.SET_NULL, related_name='reviews', null=True, blank=True
    )
    rating = models.PositiveSmallIntegerField(default=5)
    comment = models.TextField()
    sentiment_label = models.CharField(max_length=20, blank=True, default='')
    sentiment_score = models.FloatField(null=True, blank=True)
    key_topics = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Review({self.user.email}, {self.rating}★)"


class Ingredient(models.Model):
    """Tracks raw kitchen ingredient stock for Smart Inventory Management."""
    name = models.CharField(max_length=120, unique=True)
    unit = models.CharField(max_length=30, default='g')
    current_stock = models.FloatField(default=0.0)
    reorder_threshold = models.FloatField(default=500.0)
    cost_per_unit = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.name} ({self.current_stock} {self.unit})"


class DishIngredient(models.Model):
    """Maps menu dishes (Category) to required ingredient quantities per serving."""
    category = models.ForeignKey(
        Category, on_delete=models.CASCADE, related_name='recipe_ingredients'
    )
    ingredient = models.ForeignKey(
        Ingredient, on_delete=models.CASCADE, related_name='used_in_dishes'
    )
    quantity_required = models.FloatField(default=0.0)

    class Meta:
        unique_together = ('category', 'ingredient')

    def __str__(self):
        return f"{self.category.name} -> {self.ingredient.name} ({self.quantity_required}{self.ingredient.unit})"


class StockLog(models.Model):
    """Audit log of ingredient stock additions and order-driven deductions."""
    ingredient = models.ForeignKey(Ingredient, on_delete=models.CASCADE, related_name='logs')
    change_amount = models.FloatField()
    reason = models.CharField(max_length=200)
    order = models.ForeignKey(
        Order, on_delete=models.SET_NULL, null=True, blank=True, related_name='stock_logs'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.ingredient.name}: {self.change_amount:+.2f} ({self.reason})"


class RestaurantInfo(models.Model):
    """Stores restaurant timings and active offers for database-backed AI Assistant responses."""
    name = models.CharField(max_length=120, default='BookMyOrder')
    opening_time = models.CharField(max_length=20, default='10:00 AM')
    closing_time = models.CharField(max_length=20, default='11:00 PM')
    active_offers = models.TextField(blank=True, default='Flat 10% off on orders above ₹499')
    contact_phone = models.CharField(max_length=20, blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name
