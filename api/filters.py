import django_filters
from .models import Category


class ProductFilter(django_filters.FilterSet):
    name = django_filters.CharFilter(field_name="name", lookup_expr="icontains")
    food_category = django_filters.CharFilter(field_name="food_category", lookup_expr="iexact")
    is_veg = django_filters.BooleanFilter(field_name="is_veg")
    price_min = django_filters.NumberFilter(field_name="price", lookup_expr="gte")
    price_max = django_filters.NumberFilter(field_name="price", lookup_expr="lte")

    class Meta:
        model = Category
        fields = ['name', 'price', 'food_category', 'is_veg']
