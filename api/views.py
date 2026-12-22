from datetime import datetime, timedelta
from decimal import Decimal
import json
import os
import razorpay
from django.conf import settings
from django.contrib.auth import authenticate
from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import TruncDate, TruncWeek, TruncMonth
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import generics, permissions, status
from rest_framework.authentication import TokenAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAdminUser, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .filters import ProductFilter
from .models import (
    Address,
    Cart,
    Category,
    DishIngredient,
    Ingredient,
    Order,
    OrderItem,
    Review,
    StockLog,
    UserPreference,
)
from .serializers import (
    Addressserializer,
    Cartserializer,
    CategorySerializer,
    DishIngredientSerializer,
    IngredientSerializer,
    Orderserializer,
    RegisterSerializer,
    ReviewSerializer,
    StockLogSerializer,
    UserPreferenceSerializer,
)
from ai_services.recommendation import (
    get_personalized_recommendations,
    get_similar_dishes,
)
from ai_services.chatbot import process_chat_message
from ai_services.sentiment_analysis import (
    analyze_review_sentiment,
    get_review_analytics,
)
from ai_services.sales_prediction import get_sales_analytics_and_forecast
from ai_services.inventory_prediction import (
    deduct_inventory_for_order,
    get_inventory_predictions,
)


# ---------------------- USER AUTH ----------------------

@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def register_user(request):
    serializer = RegisterSerializer(data=request.data)
    if serializer.is_valid():
        user_obj = serializer.save()
        token, _ = Token.objects.get_or_create(user=user_obj)
        return Response({
            "message": "User registered successfully!",
            "token": token.key,
            "user": {
                "id": user_obj.id,
                "email": user_obj.email,
                "full_name": user_obj.full_name,
                "contact": user_obj.contact,
                "is_superuser": user_obj.is_superuser,
                "is_staff": user_obj.is_staff,
            }
        }, status=status.HTTP_201_CREATED)
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def login_user(request):
    email = request.data.get('email')
    password = request.data.get('password')
    user = authenticate(email=email, password=password)

    if user is not None:
        Token.objects.filter(user=user).delete()
        token, _ = Token.objects.get_or_create(user=user)

        return Response({
            "message": "Login successful!",
            "token": token.key,
            "user": {
                "id": user.id,
                "email": user.email,
                "full_name": user.full_name,
                "contact": user.contact,
                "is_superuser": user.is_superuser,
                "is_staff": user.is_staff,
            }
        }, status=status.HTTP_200_OK)

    return Response({"error": "Invalid email or password"}, status=status.HTTP_401_UNAUTHORIZED)


@api_view(['POST'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def logout_user(request):
    try:
        request.user.auth_token.delete()
        return Response({"message": "Logout successful!"}, status=status.HTTP_200_OK)
    except Exception:
        return Response({"error": "Invalid request or already logged out."}, status=status.HTTP_400_BAD_REQUEST)


# ---------------------- CART ----------------------

def _calculate_cart_totals(cart_items, discount=Decimal("0.00")):
    subtotal = sum(
        (Decimal(str(item.category.price)) * int(item.quantity) for item in cart_items),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"))
    delivery_charge = (
        Decimal("40.00")
        if Decimal("0.00") < subtotal < Decimal("500.00")
        else Decimal("0.00")
    )
    tax = (subtotal * Decimal("0.05")).quantize(Decimal("0.01"))
    discount = max(Decimal("0.00"), Decimal(str(discount)).quantize(Decimal("0.01")))
    grand_total = max(Decimal("0.00"), (subtotal + delivery_charge + tax - discount).quantize(Decimal("0.01")))
    item_count = sum(int(item.quantity) for item in cart_items)
    return {
        "item_count": item_count,
        "subtotal": float(subtotal),
        "delivery_charge": float(delivery_charge),
        "tax": float(tax),
        "discount": float(discount),
        "grand_total": float(grand_total),
    }


class Getcart(generics.ListCreateAPIView):
    serializer_class = Cartserializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return Cart.objects.filter(user=self.request.user).select_related('category', 'user')

    def perform_create(self, serializer):
        user = self.request.user
        category_id = self.request.data.get('category')
        try:
            category = Category.objects.get(id=category_id)
        except Category.DoesNotExist:
            raise ValidationError({'category': 'Invalid food item ID.'})

        if not category.is_available:
            raise ValidationError({'category': f"'{category.name}' is currently unavailable."})

        raw_qty = self.request.data.get('quantity')
        if raw_qty is None or raw_qty == '':
            qty = 1
        else:
            try:
                qty = int(raw_qty)
            except (TypeError, ValueError):
                raise ValidationError({'quantity': 'Quantity must be a valid integer.'})
        if qty < 1 or qty > 50:
            raise ValidationError({'quantity': 'Quantity must be between 1 and 50.'})

        existing_item = Cart.objects.filter(user=user, category=category).first()
        if existing_item:
            new_qty = existing_item.quantity + qty
            if new_qty > 50:
                raise ValidationError({'quantity': 'Maximum 50 units allowed per item in cart.'})
            existing_item.quantity = new_qty
            existing_item.save()
            serializer.instance = existing_item
            return

        serializer.save(user=user, category=category, quantity=qty)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def cart_summary_view(request):
    cart_items = list(
        Cart.objects.filter(user=request.user).select_related('category', 'user')
    )
    totals = _calculate_cart_totals(cart_items)
    serialized_items = Cartserializer(
        cart_items, many=True, context={'request': request}
    ).data
    return Response(
        {
            "items": serialized_items,
            **totals,
        },
        status=status.HTTP_200_OK,
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def clear_cart_view(request):
    deleted_count, _ = Cart.objects.filter(user=request.user).delete()
    return Response(
        {
            "message": "Cart cleared successfully.",
            "removed_count": deleted_count,
        },
        status=status.HTTP_200_OK,
    )


@api_view(['PUT'])
@permission_classes([IsAuthenticated])
def update_cart(request, pk):
    try:
        cart_item = Cart.objects.select_related('category').get(id=pk, user=request.user)
    except Cart.DoesNotExist:
        return Response({"error": "Cart item not found."}, status=status.HTTP_404_NOT_FOUND)

    try:
        new_qty = int(request.data.get("quantity"))
    except (TypeError, ValueError):
        return Response({"error": "Invalid quantity."}, status=status.HTTP_400_BAD_REQUEST)

    if new_qty < 1 or new_qty > 50:
        return Response({"error": "Quantity must be between 1 and 50."}, status=status.HTTP_400_BAD_REQUEST)

    if not cart_item.category.is_available:
        return Response({"error": f"'{cart_item.category.name}' is currently unavailable."}, status=status.HTTP_400_BAD_REQUEST)

    cart_item.quantity = new_qty
    cart_item.save()
    serializer = Cartserializer(cart_item, context={'request': request})
    return Response(serializer.data, status=status.HTTP_200_OK)


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def delete_cart_item(request, pk):
    try:
        cart_item = Cart.objects.get(id=pk, user=request.user)
    except Cart.DoesNotExist:
        return Response({"error": "Cart item not found."}, status=status.HTTP_404_NOT_FOUND)

    cart_item.delete()
    return Response({"message": "Item removed successfully."}, status=status.HTTP_204_NO_CONTENT)


# ---------------------- ORDERS & RAZORPAY CHECKOUT ----------------------

def _generate_order_number(order_id: int) -> str:
    return f"BMO-{timezone.now().strftime('%Y%m%d')}-{order_id:05d}"


def _resolve_checkout_address(request, save_inline: bool = True) -> Address:
    user = request.user
    address_id = request.data.get('address') or request.data.get('address_id')
    if address_id:
        addr = Address.objects.filter(id=address_id, user=user).first()
        if addr is None:
            raise ValidationError({'address': 'Selected delivery address was not found.'})
        return addr

    inline_payload = {
        'full_name': request.data.get('full_name', ''),
        'phone_number': request.data.get('phone_number', ''),
        'house_no': request.data.get('house_no', ''),
        'street': request.data.get('street', ''),
        'landmark': request.data.get('landmark', ''),
        'city': request.data.get('city', ''),
        'state': request.data.get('state', ''),
        'pincode': request.data.get('pincode', ''),
        'country': request.data.get('country', 'India'),
        'address_type': request.data.get('address_type', 'home'),
        'is_default': bool(request.data.get('is_default', False)),
    }
    addr_ser = Addressserializer(data=inline_payload)
    if not addr_ser.is_valid():
        raise ValidationError(addr_ser.errors)
    if save_inline:
        return addr_ser.save(user=user)
    return Address(user=user, **addr_ser.validated_data)


def _create_order_from_cart(request, serializer):
    user = request.user
    if not user or not user.is_authenticated:
        raise ValidationError("Authentication is required to place an order.")

    with transaction.atomic():
        cart_items = list(Cart.objects.filter(user=user).select_related('category'))
        if not cart_items:
            raise ValidationError("Your cart is empty.")

        unavailable = [item.category.name for item in cart_items if not item.category.is_available]
        if unavailable:
            raise ValidationError(f"Unavailable item(s) in cart: {', '.join(unavailable)}")

        totals = _calculate_cart_totals(cart_items)
        payment_method = request.data.get('payment_method', 'upi')
        order_notes = str(request.data.get('order_notes', '')).strip()
        address_id = request.data.get('address') or request.data.get('address_id')
        address_obj = None
        if address_id:
            address_obj = Address.objects.filter(id=address_id, user=user).first()

        order = serializer.save(
            user=user,
            subtotal=Decimal(str(totals['subtotal'])),
            delivery_charge=Decimal(str(totals['delivery_charge'])),
            tax=Decimal(str(totals['tax'])),
            discount=Decimal(str(totals['discount'])),
            total=int(round(totals['grand_total'])),
            payment_method=payment_method,
            payment_status='Paid',
            status='Confirmed',
            order_notes=order_notes,
            address=address_obj,
        )
        order.order_number = _generate_order_number(order.id)
        order.save(update_fields=['order_number'])

        OrderItem.objects.bulk_create([
            OrderItem(
                order=order,
                category=item.category,
                quantity=item.quantity,
                unit_price=item.category.price,
            )
            for item in cart_items
        ])

        deduct_inventory_for_order(order)
        Cart.objects.filter(user=user).delete()
        return order


class Orderitem(generics.ListCreateAPIView):
    serializer_class = Orderserializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return (
            Order.objects.filter(user=self.request.user)
            .prefetch_related('items__category')
            .select_related('address')
            .order_by('-added_on')
        )

    def perform_create(self, serializer):
        return _create_order_from_cart(self.request, serializer)


class OrderDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        qs = Order.objects.prefetch_related('items__category').select_related('address', 'user')
        if request.user.is_staff or request.user.is_superuser:
            order = qs.filter(pk=pk).first()
        else:
            order = qs.filter(pk=pk, user=request.user).first()
        if order is None:
            return Response({"error": "Order not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(Orderserializer(order, context={'request': request}).data, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def checkout_preview_view(request):
    cart_items = list(Cart.objects.filter(user=request.user).select_related('category'))
    if not cart_items:
        return Response({"error": "Your cart is empty."}, status=status.HTTP_400_BAD_REQUEST)

    unavailable = [item.category.name for item in cart_items if not item.category.is_available]
    if unavailable:
        return Response(
            {"error": f"Remove unavailable item(s) before checkout: {', '.join(unavailable)}"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    save_addr = bool(request.data.get('save_address', True))
    address_obj = _resolve_checkout_address(request, save_inline=save_addr)
    totals = _calculate_cart_totals(cart_items)

    return Response(
        {
            "address": Addressserializer(address_obj).data if address_obj.id else request.data,
            "address_id": address_obj.id,
            "items": Cartserializer(cart_items, many=True, context={'request': request}).data,
            "order_notes": str(request.data.get('order_notes', '')).strip(),
            **totals,
        },
        status=status.HTTP_200_OK,
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def razorpay_create_order_view(request):
    key_id = settings.RAZORPAY_KEY_ID
    key_secret = settings.RAZORPAY_KEY_SECRET
    if not key_id or not key_secret:
        return Response(
            {"error": "Razorpay test credentials (RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET) are not configured in backend .env."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    cart_items = list(Cart.objects.filter(user=request.user).select_related('category'))
    if not cart_items:
        return Response({"error": "Your cart is empty."}, status=status.HTTP_400_BAD_REQUEST)

    unavailable = [item.category.name for item in cart_items if not item.category.is_available]
    if unavailable:
        return Response(
            {"error": f"Unavailable item(s) in cart: {', '.join(unavailable)}"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    address_obj = _resolve_checkout_address(request, save_inline=True)
    totals = _calculate_cart_totals(cart_items)
    amount_paise = int(round(totals["grand_total"] * 100))
    if amount_paise < 100:
        return Response({"error": "Order total must be at least ₹1.00."}, status=status.HTTP_400_BAD_REQUEST)

    order_notes = str(request.data.get('order_notes', '')).strip()

    with transaction.atomic():
        order = Order.objects.create(
            user=request.user,
            subtotal=Decimal(str(totals['subtotal'])),
            delivery_charge=Decimal(str(totals['delivery_charge'])),
            tax=Decimal(str(totals['tax'])),
            discount=Decimal(str(totals['discount'])),
            total=int(round(totals['grand_total'])),
            status='Pending',
            payment_method='razorpay',
            payment_status='Pending',
            order_notes=order_notes,
            address=address_obj,
        )
        order.order_number = _generate_order_number(order.id)
        order.save(update_fields=['order_number'])

    try:
        rzp_client = razorpay.Client(auth=(key_id, key_secret))
        rzp_order = rzp_client.order.create({
            "amount": amount_paise,
            "currency": "INR",
            "receipt": order.order_number,
            "payment_capture": 1,
        })
    except Exception as exc:
        order.payment_status = 'Failed'
        order.status = 'Cancelled'
        order.save(update_fields=['payment_status', 'status', 'updated_at'])
        return Response(
            {"error": f"Unable to initiate Razorpay payment order: {str(exc)}"},
            status=status.HTTP_502_BAD_GATEWAY,
        )

    order.razorpay_order_id = rzp_order['id']
    order.save(update_fields=['razorpay_order_id', 'updated_at'])

    return Response(
        {
            "order_id": order.id,
            "order_number": order.order_number,
            "razorpay_order_id": rzp_order['id'],
            "razorpay_key_id": key_id,
            "amount": amount_paise,
            "currency": "INR",
            **totals,
            "customer": {
                "name": address_obj.full_name or request.user.full_name,
                "email": request.user.email,
                "contact": address_obj.phone_number or request.user.contact,
            },
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def razorpay_verify_payment_view(request):
    razorpay_order_id = str(request.data.get('razorpay_order_id', '')).strip()
    if not razorpay_order_id:
        return Response({"error": "razorpay_order_id is required."}, status=status.HTTP_400_BAD_REQUEST)

    order = Order.objects.filter(user=request.user, razorpay_order_id=razorpay_order_id).first()
    if order is None:
        return Response({"error": "Payment order not found."}, status=status.HTTP_404_NOT_FOUND)

    # Handle explicit failure / cancellation report from client
    if str(request.data.get('status', '')).lower() == 'failed':
        if order.payment_status != 'Paid':
            order.payment_status = 'Failed'
            order.save(update_fields=['payment_status', 'updated_at'])
        return Response(
            {
                "verified": False,
                "payment_status": order.payment_status,
                "order_id": order.id,
                "order_number": order.order_number,
                "message": "Payment failed or cancelled. Your cart items are still saved.",
            },
            status=status.HTTP_200_OK,
        )

    razorpay_payment_id = str(request.data.get('razorpay_payment_id', '')).strip()
    razorpay_signature = str(request.data.get('razorpay_signature', '')).strip()
    if not razorpay_payment_id or not razorpay_signature:
        return Response(
            {"error": "razorpay_payment_id and razorpay_signature are required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    # Duplicate payment protection
    if order.payment_status == 'Paid':
        if order.razorpay_payment_id == razorpay_payment_id:
            return Response(
                {
                    "verified": True,
                    "already_verified": True,
                    "order": Orderserializer(order, context={'request': request}).data,
                },
                status=status.HTTP_200_OK,
            )
        return Response(
            {"error": "This order has already been paid with another transaction."},
            status=status.HTTP_409_CONFLICT,
        )

    key_id = settings.RAZORPAY_KEY_ID
    key_secret = settings.RAZORPAY_KEY_SECRET
    if not key_id or not key_secret:
        return Response(
            {"error": "Razorpay credentials are not configured."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    try:
        rzp_client = razorpay.Client(auth=(key_id, key_secret))
        rzp_client.utility.verify_payment_signature({
            "razorpay_order_id": razorpay_order_id,
            "razorpay_payment_id": razorpay_payment_id,
            "razorpay_signature": razorpay_signature,
        })
    except Exception:
        order.payment_status = 'Failed'
        order.save(update_fields=['payment_status', 'updated_at'])
        return Response(
            {"error": "Payment signature verification failed."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    with transaction.atomic():
        cart_items = list(Cart.objects.filter(user=request.user).select_related('category'))
        if not order.items.exists():
            if not cart_items:
                return Response(
                    {"error": "Cart is empty; cannot finalize order items."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            OrderItem.objects.bulk_create([
                OrderItem(
                    order=order,
                    category=item.category,
                    quantity=item.quantity,
                    unit_price=item.category.price,
                )
                for item in cart_items
            ])
            deduct_inventory_for_order(order)

        order.payment_status = 'Paid'
        order.status = 'Confirmed'
        order.razorpay_payment_id = razorpay_payment_id
        order.razorpay_signature = razorpay_signature
        order.save(
            update_fields=[
                'payment_status',
                'status',
                'razorpay_payment_id',
                'razorpay_signature',
                'updated_at',
            ]
        )
        Cart.objects.filter(user=request.user).delete()

    return Response(
        {
            "verified": True,
            "order": Orderserializer(order, context={'request': request}).data,
        },
        status=status.HTTP_200_OK,
    )


class Orderitems1(generics.ListCreateAPIView):
    serializer_class = Orderserializer
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAdminUser]

    def get_queryset(self):
        return Order.objects.all().prefetch_related('items__category').select_related('user').order_by('-added_on')

    def perform_create(self, serializer):
        return _create_order_from_cart(self.request, serializer)


# ---------------------- ADDRESSES ----------------------

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def add_address(request):
    serializer = Addressserializer(data=request.data)
    if serializer.is_valid():
        serializer.save(user=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_addresses(request):
    addresses = Address.objects.filter(user=request.user).order_by('-created_at')
    serializer = Addressserializer(addresses, many=True)
    return Response(serializer.data, status=status.HTTP_200_OK)


# ---------------------- CATEGORIES / MENU ----------------------

# ---------------------- CATEGORIES / MENU ----------------------

PRESET_FOOD_CATALOG = [
    # South Indian
    {"name": "Idli", "price": "60.00", "food_category": "South Indian", "is_veg": True, "default_img": "categories/idli.jpg", "ingredients": "Rice, urad dal, fenugreek seeds", "description": "Steamed soft South Indian rice cakes served with chutney and sambar.", "prep_time_mins": 10},
    {"name": "Masala Dosa", "price": "110.00", "food_category": "South Indian", "is_veg": True, "default_img": "categories/masala_dosa.jpg", "ingredients": "Rice batter, potato masala, mustard seeds, curry leaves", "description": "Crispy golden dosa stuffed with spiced potato masala.", "prep_time_mins": 15},
    {"name": "Plain Dosa", "price": "80.00", "food_category": "South Indian", "is_veg": True, "default_img": "categories/plain_dosa.jpg", "ingredients": "Fermented rice and urad dal batter, ghee", "description": "Classic crispy South Indian crepe served with sambar and coconut chutney.", "prep_time_mins": 12},
    {"name": "Vada", "price": "70.00", "food_category": "South Indian", "is_veg": True, "default_img": "categories/vada.jpg", "ingredients": "Urad dal, black pepper, curry leaves, onion", "description": "Crispy savory medu vada fried golden and served with chutney.", "prep_time_mins": 12},
    {"name": "Puri", "price": "85.00", "food_category": "South Indian", "is_veg": True, "default_img": "categories/puri.jpg", "ingredients": "Whole wheat flour, potato bhaji, spices", "description": "Fluffy deep-fried wheat puris paired with mild potato masala.", "prep_time_mins": 15},
    {"name": "Pongal", "price": "90.00", "food_category": "South Indian", "is_veg": True, "default_img": "categories/pongal.jpg", "ingredients": "Rice, moong dal, black pepper, cumin, ghee, cashews", "description": "Warm comforting ven pongal tempered with ghee, pepper, and cashews.", "prep_time_mins": 15},
    {"name": "Upma", "price": "75.00", "food_category": "South Indian", "is_veg": True, "default_img": "categories/upma.jpg", "ingredients": "Semolina, mustard seeds, curry leaves, vegetables, ginger", "description": "Savory roasted semolina breakfast cooked with herbs and vegetables.", "prep_time_mins": 12},
    # North Indian
    {"name": "Veg Biryani", "price": "190.00", "food_category": "North Indian", "is_veg": True, "default_img": "categories/veg_biryani.jpg", "ingredients": "Basmati rice, mixed vegetables, saffron, biryani spices, mint", "description": "Aromatic basmati rice layered with spiced seasonal vegetables.", "prep_time_mins": 25},
    {"name": "Paneer Butter Masala", "price": "240.00", "food_category": "North Indian", "is_veg": True, "default_img": "categories/paneer_butter_masala.jpg", "ingredients": "Paneer, tomato puree, butter, cream, cashews, garam masala", "description": "Soft cottage cheese cubes simmered in rich creamy tomato butter gravy.", "prep_time_mins": 20},
    {"name": "Butter Naan", "price": "55.00", "food_category": "North Indian", "is_veg": True, "default_img": "categories/butter_naan.jpg", "ingredients": "Refined flour, yogurt, butter", "description": "Soft tandoor-baked flatbread brushed generously with melted butter.", "prep_time_mins": 10},
    {"name": "Chapati", "price": "30.00", "food_category": "North Indian", "is_veg": True, "default_img": "categories/chapati.jpg", "ingredients": "Whole wheat flour, water", "description": "Freshly cooked soft whole-wheat tawa roti.", "prep_time_mins": 8},
    {"name": "Jeera Rice", "price": "140.00", "food_category": "North Indian", "is_veg": True, "default_img": "categories/jeera_rice.jpg", "ingredients": "Basmati rice, cumin seeds, ghee, coriander", "description": "Fragrant basmati rice tempered with roasted cumin seeds.", "prep_time_mins": 15},
    {"name": "Dal Tadka", "price": "160.00", "food_category": "North Indian", "is_veg": True, "default_img": "categories/dal_tadka.jpg", "ingredients": "Toor dal, garlic, cumin, red chilli, ghee, tomato", "description": "Yellow lentils finished with a sizzling garlic-cumin tempering.", "prep_time_mins": 18},
    # Fast Food
    {"name": "Veg Burger", "price": "120.00", "food_category": "Fast Food", "is_veg": True, "default_img": "categories/veg_burger.jpg", "ingredients": "Burger bun, crispy veg patty, lettuce, tomato, cheese, mayo", "description": "Crispy spiced vegetable patty burger with fresh veggies and creamy sauce.", "prep_time_mins": 15},
    {"name": "Pizza", "price": "220.00", "food_category": "Fast Food", "is_veg": True, "default_img": "categories/pizza.jpg", "ingredients": "Pizza dough, tomato sauce, mozzarella cheese, bell peppers, oregano", "description": "Oven-baked cheesy vegetable pizza topped with herbs.", "prep_time_mins": 20},
    {"name": "French Fries", "price": "95.00", "food_category": "Fast Food", "is_veg": True, "default_img": "categories/french_fries.jpg", "ingredients": "Potatoes, sea salt", "description": "Golden crispy salted potato fries.", "prep_time_mins": 10},
    {"name": "Sandwich", "price": "110.00", "food_category": "Fast Food", "is_veg": True, "default_img": "categories/sandwich.jpg", "ingredients": "Bread, cucumber, tomato, potato, green chutney, cheese", "description": "Toasted grilled vegetable sandwich with mint chutney.", "prep_time_mins": 12},
    {"name": "Veg Fried Rice", "price": "150.00", "food_category": "Fast Food", "is_veg": True, "default_img": "categories/veg_fried_rice.jpg", "ingredients": "Rice, carrot, cabbage, spring onion, soy sauce, pepper", "description": "Wok-tossed vegetable fried rice seasoned with soy and aromatics.", "prep_time_mins": 15},
    {"name": "Noodles", "price": "145.00", "food_category": "Fast Food", "is_veg": True, "default_img": "categories/noodles.jpg", "ingredients": "Hakka noodles, cabbage, carrot, capsicum, soy sauce, garlic", "description": "Stir-fried vegetable Hakka noodles with crunchy veggies.", "prep_time_mins": 15},
    # Beverages
    {"name": "Tea", "price": "30.00", "food_category": "Beverages", "is_veg": True, "default_img": "categories/tea.jpg", "ingredients": "Tea leaves, milk, sugar, cardamom, ginger", "description": "Hot freshly brewed Indian masala chai.", "prep_time_mins": 5},
    {"name": "Coffee", "price": "45.00", "food_category": "Beverages", "is_veg": True, "default_img": "categories/coffee.jpg", "ingredients": "Coffee decoction, milk, sugar", "description": "Rich frothy hot filter coffee.", "prep_time_mins": 5},
    {"name": "Fresh Lime Juice", "price": "50.00", "food_category": "Beverages", "is_veg": True, "default_img": "categories/fresh_lime_juice.jpg", "ingredients": "Fresh lime, chilled water, sugar, mint", "description": "Refreshing freshly squeezed lime cooler.", "prep_time_mins": 5},
    {"name": "Badam Milk", "price": "80.00", "food_category": "Beverages", "is_veg": True, "default_img": "categories/badam_milk.jpg", "ingredients": "Almonds, milk, saffron, cardamom, sugar", "description": "Creamy saffron-almond milk served warm or chilled.", "prep_time_mins": 8},
    {"name": "Cold Coffee", "price": "95.00", "food_category": "Beverages", "is_veg": True, "default_img": "categories/cold_coffee.jpg", "ingredients": "Espresso, chilled milk, ice, sugar, chocolate drizzle", "description": "Blended iced coffee topped with rich foam.", "prep_time_mins": 7},
]

PRESET_IMAGE_BY_NAME = {
    item["name"].lower(): item["default_img"]
    for item in PRESET_FOOD_CATALOG
}


class CategoryListCreate(generics.ListCreateAPIView):
    serializer_class = CategorySerializer

    def get_queryset(self):
        qs = Category.objects.all()
        params = self.request.query_params
        if params.get("available_only", "").lower() in ("true", "1", "yes"):
            qs = qs.filter(is_available=True)
        cat_filter = params.get("food_category") or params.get("category")
        if cat_filter and cat_filter.lower() != "all":
            qs = qs.filter(food_category__iexact=cat_filter.strip())
        search = params.get("search") or params.get("name")
        if search and search.strip():
            qs = qs.filter(name__icontains=search.strip())
        sort = params.get("sort")
        if sort == "price_asc":
            return qs.order_by("price", "id")
        if sort == "price_desc":
            return qs.order_by("-price", "id")
        return qs.order_by("id")

    def get_authenticators(self):
        if getattr(self, 'request', None) and self.request.method == 'GET':
            return []
        return [TokenAuthentication()]

    def get_permissions(self):
        if getattr(self, 'request', None) and self.request.method == 'GET':
            return [AllowAny()]
        return [IsAdminUser()]

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context.update({"request": self.request})
        return context


class CategoryDetailView(generics.RetrieveUpdateDestroyAPIView):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer

    def get_authenticators(self):
        if getattr(self, 'request', None) and self.request.method == 'GET':
            return []
        return [TokenAuthentication()]

    def get_permissions(self):
        if getattr(self, 'request', None) and self.request.method == 'GET':
            return [AllowAny()]
        return [IsAdminUser()]

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context.update({"request": self.request})
        return context


@api_view(['GET'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAdminUser])
def food_preset_catalog(request):
    existing_names = {
        name.strip().lower()
        for name in Category.objects.values_list('name', flat=True)
    }
    presets_with_status = [
        {
            **item,
            "default_img_url": request.build_absolute_uri(
                f"{settings.MEDIA_URL}{item['default_img']}"
            )
            if os.path.isfile(os.path.join(settings.MEDIA_ROOT, item["default_img"]))
            else None,
            "already_saved": item["name"].strip().lower() in existing_names,
        }
        for item in PRESET_FOOD_CATALOG
    ]
    return Response(
        {
            "presets": presets_with_status,
            "total_saved_in_db": Category.objects.count(),
        },
        status=status.HTTP_200_OK,
    )


@api_view(['POST'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAdminUser])
def bulk_create_categories(request):
    raw_items = request.data.get('items')
    if isinstance(raw_items, str):
        try:
            items_data = json.loads(raw_items)
        except json.JSONDecodeError:
            return Response(
                {"error": "Invalid JSON format for items."},
                status=status.HTTP_400_BAD_REQUEST,
            )
    elif isinstance(raw_items, list):
        items_data = raw_items
    else:
        return Response(
            {"error": "Please provide a non-empty list of food items."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if not items_data:
        return Response(
            {"error": "Please select at least one food item to save."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    existing_names = {
        name.strip().lower()
        for name in Category.objects.values_list('name', flat=True)
    }
    seen_in_batch = set()
    to_create = []
    skipped_duplicates = []
    validation_errors = []

    for idx, entry in enumerate(items_data):
        if not isinstance(entry, dict):
            validation_errors.append(f"Item #{idx + 1} must be an object.")
            continue

        name = str(entry.get('name', '')).strip()
        if not name:
            validation_errors.append(f"Item #{idx + 1}: name cannot be blank.")
            continue

        name_key = name.lower()
        if name_key in existing_names or name_key in seen_in_batch:
            skipped_duplicates.append(name)
            continue

        payload = {
            "name": name,
            "price": entry.get("price"),
            "food_category": str(entry.get("food_category") or "Main Course").strip(),
            "is_veg": entry.get("is_veg", True),
            "ingredients": str(entry.get("ingredients") or ""),
            "description": str(entry.get("description") or ""),
            "is_available": entry.get("is_available", True),
            "prep_time_mins": entry.get("prep_time_mins") or 15,
        }
        uploaded_img = request.FILES.get(f"img_{idx}")
        if uploaded_img is not None:
            payload["img"] = uploaded_img

        serializer = CategorySerializer(data=payload, context={"request": request})
        if not serializer.is_valid():
            validation_errors.append({name: serializer.errors})
            continue

        seen_in_batch.add(name_key)
        to_create.append(serializer)

    if validation_errors:
        return Response(
            {"error": "Some selected items failed validation.", "details": validation_errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if not to_create:
        return Response(
            {
                "error": "All selected food items already exist in TiDB.",
                "skipped_duplicates": skipped_duplicates,
                "total_saved_in_db": Category.objects.count(),
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    created_objs = []
    with transaction.atomic():
        for idx, ser in enumerate(to_create):
            obj = ser.save()
            if not obj.img:
                default_rel = PRESET_IMAGE_BY_NAME.get(obj.name.strip().lower())
                if default_rel and os.path.isfile(os.path.join(settings.MEDIA_ROOT, default_rel)):
                    obj.img = default_rel
                    obj.save(update_fields=["img"])
            created_objs.append(obj)

    serialized_created = CategorySerializer(
        created_objs, many=True, context={"request": request}
    ).data

    return Response(
        {
            "created_count": len(created_objs),
            "skipped_duplicates": skipped_duplicates,
            "total_saved_in_db": Category.objects.count(),
            "created_items": serialized_created,
        },
        status=status.HTTP_201_CREATED,
    )


class ProductList(generics.ListAPIView):
    queryset = Category.objects.all().order_by('id')
    serializer_class = CategorySerializer
    authentication_classes = []
    permission_classes = [AllowAny]
    filter_backends = [DjangoFilterBackend]
    filterset_class = ProductFilter


# ---------------------- PROFITS & ANALYTICS ----------------------

class DaywiseProfits(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAdminUser]

    def get(self, request):
        profits = (
            Order.objects.annotate(day=TruncDate('added_on'))
            .values('day')
            .annotate(total_sum=Sum('total'))
            .order_by('day')
        )
        return Response(profits)


@api_view(["GET"])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAdminUser])
def week_profits(request):
    data = (
        Order.objects.annotate(week=TruncWeek("added_on"))
        .values("week")
        .annotate(total_sum=Sum("total"))
        .order_by("week")
    )
    result = [
        {"week": d["week"].strftime("%Y-%m-%d"), "total_sum": d["total_sum"]}
        for d in data if d["week"] is not None
    ]
    return Response(result)


@api_view(["GET"])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAdminUser])
def month_profits(request):
    data = (
        Order.objects.annotate(month=TruncMonth("added_on"))
        .values("month")
        .annotate(total_sum=Sum("total"))
        .order_by("month")
    )
    result = [
        {"month": d["month"].strftime("%Y-%m-%d"), "total_sum": d["total_sum"]}
        for d in data if d["month"] is not None
    ]
    return Response(result)


def _build_item_sales_summary(items):
    if not items.exists():
        return {
            "pie_chart": [],
            "total_quantity": 0,
            "total_sales": 0,
        }

    pie_chart = items.values("category__name").annotate(quantity=Sum("quantity"))
    total_quantity = items.aggregate(Sum("quantity"))["quantity__sum"] or 0
    total_sales = sum(i.total_price for i in items)

    return {
        "pie_chart": [
            {"name": p["category__name"], "quantity": p["quantity"]}
            for p in pie_chart
        ],
        "total_quantity": total_quantity,
        "total_sales": total_sales,
    }


@api_view(['GET'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAdminUser])
def orders_by_day(request, date):
    try:
        day = datetime.strptime(date, "%Y-%m-%d").date()
        items = OrderItem.objects.filter(ordered_date__date=day).select_related('category')
        return Response(_build_item_sales_summary(items))
    except ValueError:
        return Response({"error": "Invalid date format. Expected YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
    except Exception as e:
        return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['GET'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAdminUser])
def orders_by_week(request, week):
    try:
        year, week_num = week.split("-W")
        first_day = datetime.strptime(f"{int(year)}-W{int(week_num)}-1", "%G-W%V-%u").date()
        last_day = first_day + timedelta(days=6)
        items = OrderItem.objects.filter(
            ordered_date__date__range=[first_day, last_day]
        ).select_related('category')
        return Response(_build_item_sales_summary(items))
    except ValueError:
        return Response({"error": "Invalid week format. Expected YYYY-Www."}, status=status.HTTP_400_BAD_REQUEST)
    except Exception as e:
        return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['GET'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAdminUser])
def orders_by_month(request, month):
    try:
        year_str, month_str = month.split("-")
        year, month_num = int(year_str), int(month_str)
        first_day = datetime(year, month_num, 1).date()

        if month_num == 12:
            last_day = datetime(year, 12, 31).date()
        else:
            last_day = datetime(year, month_num + 1, 1).date() - timedelta(days=1)

        items = OrderItem.objects.filter(
            ordered_date__date__range=[first_day, last_day]
        ).select_related('category')
        return Response(_build_item_sales_summary(items))
    except ValueError:
        return Response({"error": "Invalid month format. Expected YYYY-MM."}, status=status.HTTP_400_BAD_REQUEST)
    except Exception as e:
        return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# ---------------------- AI RECOMMENDATIONS & PREFERENCES ----------------------

@api_view(['GET'])
def recommended_dishes(request):
    dietary = request.query_params.get('dietary')
    food_category = request.query_params.get('food_category')
    max_budget_raw = request.query_params.get('max_budget')
    limit_raw = request.query_params.get('limit', 6)

    max_budget = None
    if max_budget_raw not in (None, ''):
        try:
            max_budget = float(max_budget_raw)
        except ValueError:
            return Response(
                {"error": "Invalid max_budget parameter."},
                status=status.HTTP_400_BAD_REQUEST,
            )

    try:
        limit = int(limit_raw)
    except (TypeError, ValueError):
        limit = 6

    result = get_personalized_recommendations(
        user=request.user,
        dietary=dietary,
        max_budget=max_budget,
        food_category=food_category,
        limit=limit,
    )

    serialized_recs = [
        {
            "dish": CategorySerializer(item["dish_obj"], context={"request": request}).data,
            "score": item["score"],
            "reason": item["reason"],
            "order_count": item["order_count"],
        }
        for item in result["recommendations"]
    ]

    serialized_popular = [
        {
            "dish": CategorySerializer(item["dish_obj"], context={"request": request}).data,
            "order_count": item["order_count"],
        }
        for item in result["popular_dishes"]
    ]

    return Response(
        {
            "personalized": result["personalized"],
            "based_on_orders_count": result["based_on_orders_count"],
            "preferences_applied": result["preferences_applied"],
            "ai_summary": result["ai_summary"],
            "recommendations": serialized_recs,
            "popular_dishes": serialized_popular,
        },
        status=status.HTTP_200_OK,
    )


@api_view(['GET'])
def similar_dishes(request, pk):
    try:
        limit = int(request.query_params.get('limit', 4))
    except (TypeError, ValueError):
        limit = 4

    result = get_similar_dishes(dish_id=pk, limit=limit)
    if result is None:
        return Response({"error": "Dish not found."}, status=status.HTTP_404_NOT_FOUND)

    return Response(
        {
            "dish": CategorySerializer(result["dish"], context={"request": request}).data,
            "similar_dishes": [
                {
                    "dish": CategorySerializer(item["dish_obj"], context={"request": request}).data,
                    "similarity_score": item["similarity_score"],
                    "reason": item["reason"],
                }
                for item in result["similar_dishes"]
            ],
        },
        status=status.HTTP_200_OK,
    )


class UserPreferenceView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        pref, _ = UserPreference.objects.get_or_create(user=request.user)
        serializer = UserPreferenceSerializer(pref)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def put(self, request):
        return self._update(request, partial=False)

    def patch(self, request):
        return self._update(request, partial=True)

    def _update(self, request, partial: bool):
        pref, _ = UserPreference.objects.get_or_create(user=request.user)
        serializer = UserPreferenceSerializer(pref, data=request.data, partial=partial)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


# ---------------------- AI RESTAURANT CHATBOT ----------------------

@api_view(['POST'])
def chatbot_query(request):
    message = request.data.get('message')
    if not isinstance(message, str) or not message.strip():
        return Response(
            {"error": "Please enter a non-empty message."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if len(message) > 1000:
        return Response(
            {"error": "Message is too long (maximum 1000 characters)."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    history = request.data.get('history', [])
    if history is not None and not isinstance(history, list):
        return Response(
            {"error": "History must be a list of chat turns."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        result = process_chat_message(
            user=request.user,
            message=message,
            history=history,
        )
        serialized_dishes = [
            CategorySerializer(d, context={"request": request}).data
            for d in result["matched_dishes"]
        ]
        return Response(
            {
                "reply": result["reply"],
                "source": result["source"],
                "matched_dishes": serialized_dishes,
                "suggestions": result["suggestions"],
            },
            status=status.HTTP_200_OK,
        )
    except Exception:
        return Response(
            {"error": "AI assistant encountered an unexpected error. Please try again."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


# ---------------------- REVIEWS & SENTIMENT ANALYSIS ----------------------

class ReviewListCreateView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAuthenticated()]
        return []

    def get(self, request):
        reviews = Review.objects.select_related('user', 'category').order_by('-created_at')
        category_id = request.query_params.get('category')
        sentiment = request.query_params.get('sentiment')
        if category_id:
            reviews = reviews.filter(category_id=category_id)
        if sentiment:
            reviews = reviews.filter(sentiment_label__iexact=sentiment)
        serializer = ReviewSerializer(reviews[:50], many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request):
        rating_raw = request.data.get('rating', 5)
        try:
            rating = int(rating_raw)
        except (TypeError, ValueError):
            return Response({"error": "Rating must be an integer between 1 and 5."}, status=status.HTTP_400_BAD_REQUEST)
        if rating < 1 or rating > 5:
            return Response({"error": "Rating must be between 1 and 5."}, status=status.HTTP_400_BAD_REQUEST)

        comment = request.data.get('comment', '')
        if not isinstance(comment, str) or not comment.strip():
            return Response({"error": "Please provide a review comment."}, status=status.HTTP_400_BAD_REQUEST)

        order_id = request.data.get('order')
        if order_id is not None and order_id != '':
            if not Order.objects.filter(id=order_id, user=request.user).exists():
                return Response(
                    {"error": "Referenced order was not found for your account."},
                    status=status.HTTP_404_NOT_FOUND,
                )

        serializer = ReviewSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        sentiment = analyze_review_sentiment(comment=comment, rating=rating)
        review = serializer.save(
            user=request.user,
            sentiment_label=sentiment["sentiment_label"],
            sentiment_score=sentiment["sentiment_score"],
            key_topics=sentiment["key_topics"],
        )
        return Response(ReviewSerializer(review).data, status=status.HTTP_201_CREATED)


# ---------------------- ADMIN ORDER STATUS & AI ANALYTICS ----------------------

@api_view(['PUT', 'PATCH'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAdminUser])
def admin_update_order_status(request, pk):
    try:
        order = Order.objects.get(pk=pk)
    except Order.DoesNotExist:
        return Response({"error": "Order not found."}, status=status.HTTP_404_NOT_FOUND)

    new_status = request.data.get('status')
    valid_statuses = {choice[0] for choice in Order.STATUS_CHOICES}
    if new_status not in valid_statuses:
        return Response(
            {"error": f"Invalid status. Must be one of: {', '.join(sorted(valid_statuses))}"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    order.status = new_status
    order.save(update_fields=['status', 'updated_at'])
    return Response(Orderserializer(order, context={'request': request}).data, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([IsAdminUser])
def admin_sales_prediction(request):
    try:
        days = int(request.query_params.get('days', 7))
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 30))
    data = get_sales_analytics_and_forecast(forecast_days=days)
    return Response(data, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([IsAdminUser])
def admin_review_analytics(request):
    analytics = get_review_analytics()
    recent_reviews = ReviewSerializer(
        Review.objects.select_related('user', 'category').order_by('-created_at')[:20],
        many=True,
    ).data
    analytics["recent_reviews"] = recent_reviews
    return Response(analytics, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([IsAdminUser])
def admin_inventory_dashboard(request):
    try:
        days = int(request.query_params.get('days', 7))
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 30))
    data = get_inventory_predictions(forecast_days=days)
    logs = StockLogSerializer(
        StockLog.objects.select_related('ingredient').order_by('-created_at')[:20],
        many=True,
    ).data
    recipes = DishIngredientSerializer(
        DishIngredient.objects.select_related('category', 'ingredient').order_by('category__name'),
        many=True,
    ).data
    data["recent_logs"] = logs
    data["recipes"] = recipes
    return Response(data, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([IsAdminUser])
def admin_create_ingredient(request):
    serializer = IngredientSerializer(data=request.data)
    if serializer.is_valid():
        ing = serializer.save()
        if float(ing.current_stock) > 0:
            StockLog.objects.create(
                ingredient=ing,
                change_amount=float(ing.current_stock),
                reason="Initial stock entry",
            )
        return Response(IngredientSerializer(ing).data, status=status.HTTP_201_CREATED)
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(['POST'])
@permission_classes([IsAdminUser])
def admin_restock_ingredient(request, pk):
    try:
        ing = Ingredient.objects.get(pk=pk)
    except Ingredient.DoesNotExist:
        return Response({"error": "Ingredient not found."}, status=status.HTTP_404_NOT_FOUND)

    try:
        quantity = float(request.data.get('quantity', 0))
    except (TypeError, ValueError):
        return Response({"error": "Quantity must be a positive number."}, status=status.HTTP_400_BAD_REQUEST)

    if quantity <= 0:
        return Response({"error": "Restock quantity must be greater than zero."}, status=status.HTTP_400_BAD_REQUEST)

    reason = str(request.data.get('reason') or "Admin restock")[:200]
    ing.current_stock = round(float(ing.current_stock) + quantity, 3)
    ing.save(update_fields=['current_stock', 'updated_at'])

    StockLog.objects.create(
        ingredient=ing,
        change_amount=quantity,
        reason=reason,
    )
    return Response(IngredientSerializer(ing).data, status=status.HTTP_200_OK)


@api_view(['GET', 'POST'])
@permission_classes([IsAdminUser])
def admin_dish_recipes(request):
    if request.method == 'GET':
        recipes = DishIngredient.objects.select_related('category', 'ingredient').order_by('category__name')
        return Response(DishIngredientSerializer(recipes, many=True).data, status=status.HTTP_200_OK)

    category_id = request.data.get('category')
    ingredient_id = request.data.get('ingredient')
    try:
        qty_req = float(request.data.get('quantity_required', 0))
    except (TypeError, ValueError):
        return Response({"error": "quantity_required must be a valid number."}, status=status.HTTP_400_BAD_REQUEST)

    if qty_req <= 0:
        return Response({"error": "quantity_required must be greater than zero."}, status=status.HTTP_400_BAD_REQUEST)

    if not Category.objects.filter(pk=category_id).exists() or not Ingredient.objects.filter(pk=ingredient_id).exists():
        return Response({"error": "Invalid dish or ingredient ID."}, status=status.HTTP_400_BAD_REQUEST)

    recipe, created = DishIngredient.objects.update_or_create(
        category_id=category_id,
        ingredient_id=ingredient_id,
        defaults={"quantity_required": qty_req},
    )
    code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return Response(DishIngredientSerializer(recipe).data, status=code)



