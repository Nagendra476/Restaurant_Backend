from django.contrib.auth import authenticate
from rest_framework import serializers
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


class RegisterSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['full_name', 'email', 'contact', 'password']
        extra_kwargs = {'password': {'write_only': True}}

    def create(self, validated_data):
        user = User.objects.create_user(
            email=validated_data['email'],
            full_name=validated_data['full_name'],
            contact=validated_data['contact'],
            password=validated_data['password']
        )
        return user


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField()

    def validate(self, data):
        user = authenticate(email=data['email'], password=data['password'])
        if user and user.is_active:
            return user
        raise serializers.ValidationError("Invalid credentials")


class CategorySerializer(serializers.ModelSerializer):
    img = serializers.ImageField(required=False, allow_null=True)

    class Meta:
        model = Category
        fields = [
            'id',
            'name',
            'price',
            'img',
            'food_category',
            'is_veg',
            'ingredients',
            'description',
            'is_available',
            'prep_time_mins',
        ]

    def validate_name(self, value):
        clean_name = value.strip()
        if not clean_name:
            raise serializers.ValidationError("Food item name cannot be blank.")
        qs = Category.objects.filter(name__iexact=clean_name)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(f"Food item '{clean_name}' already exists.")
        return clean_name

    def validate_price(self, value):
        if value is None or value <= 0:
            raise serializers.ValidationError("Price must be greater than 0.")
        return value


class Cartserializer(serializers.ModelSerializer):
    category = CategorySerializer(read_only=True)
    user = RegisterSerializer(read_only=True)

    class Meta:
        model = Cart
        fields = ['id', 'category', 'user', 'quantity', 'added_on']


class Addressserializer(serializers.ModelSerializer):
    class Meta:
        model = Address
        fields = '__all__'
        read_only_fields = ['user']


class OrderItemserializer(serializers.ModelSerializer):
    category = CategorySerializer(read_only=True)
    unit_price = serializers.SerializerMethodField()
    total_price = serializers.SerializerMethodField()

    class Meta:
        model = OrderItem
        fields = ['id', 'category', 'quantity', 'unit_price', 'total_price', 'ordered_date']

    def get_unit_price(self, obj):
        price = obj.unit_price if obj.unit_price is not None else obj.category.price
        return float(price)

    def get_total_price(self, obj):
        return obj.total_price


class Orderserializer(serializers.ModelSerializer):
    user = RegisterSerializer(read_only=True)
    items = OrderItemserializer(many=True, read_only=True)
    address_detail = Addressserializer(source='address', read_only=True)

    class Meta:
        model = Order
        fields = [
            'id',
            'order_number',
            'user',
            'subtotal',
            'delivery_charge',
            'tax',
            'discount',
            'total',
            'status',
            'payment_method',
            'payment_status',
            'razorpay_order_id',
            'razorpay_payment_id',
            'order_notes',
            'address',
            'address_detail',
            'added_on',
            'updated_at',
            'items',
        ]
        read_only_fields = [
            'id',
            'order_number',
            'user',
            'subtotal',
            'delivery_charge',
            'tax',
            'discount',
            'total',
            'payment_status',
            'razorpay_order_id',
            'razorpay_payment_id',
            'added_on',
            'updated_at',
            'items',
        ]


class OrderItemSummarySerializer(serializers.Serializer):
    name = serializers.CharField()
    quantity = serializers.IntegerField()


class ItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = Item
        fields = ['id', 'name', 'price', 'description', 'category', 'image']


class UserPreferenceSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserPreference
        fields = [
            'id',
            'dietary_preference',
            'favorite_categories',
            'spice_level',
            'max_budget',
            'updated_at',
        ]
        read_only_fields = ['id', 'updated_at']


class ReviewSerializer(serializers.ModelSerializer):
    user_name = serializers.CharField(source='user.full_name', read_only=True)
    dish_name = serializers.CharField(source='category.name', read_only=True)

    class Meta:
        model = Review
        fields = [
            'id',
            'user',
            'user_name',
            'category',
            'dish_name',
            'order',
            'rating',
            'comment',
            'sentiment_label',
            'sentiment_score',
            'key_topics',
            'created_at',
        ]
        read_only_fields = [
            'id',
            'user',
            'user_name',
            'dish_name',
            'sentiment_label',
            'sentiment_score',
            'key_topics',
            'created_at',
        ]


class IngredientSerializer(serializers.ModelSerializer):
    class Meta:
        model = Ingredient
        fields = [
            'id',
            'name',
            'unit',
            'current_stock',
            'reorder_threshold',
            'cost_per_unit',
            'updated_at',
        ]
        read_only_fields = ['id', 'updated_at']


class DishIngredientSerializer(serializers.ModelSerializer):
    ingredient_name = serializers.CharField(source='ingredient.name', read_only=True)
    ingredient_unit = serializers.CharField(source='ingredient.unit', read_only=True)

    class Meta:
        model = DishIngredient
        fields = ['id', 'category', 'ingredient', 'ingredient_name', 'ingredient_unit', 'quantity_required']


class StockLogSerializer(serializers.ModelSerializer):
    ingredient_name = serializers.CharField(source='ingredient.name', read_only=True)

    class Meta:
        model = StockLog
        fields = ['id', 'ingredient', 'ingredient_name', 'change_amount', 'reason', 'order', 'created_at']


class RestaurantInfoSerializer(serializers.ModelSerializer):
    class Meta:
        model = RestaurantInfo
        fields = ['id', 'name', 'opening_time', 'closing_time', 'active_offers', 'contact_phone', 'updated_at']
