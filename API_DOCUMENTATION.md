# BookMyOrder AI-Powered REST API Documentation

Base URL (Local): `http://127.0.0.1:8000/api`  
Authentication: Django REST Framework `TokenAuthentication`  
Header format for protected endpoints: `Authorization: Token <token>`

---

## 1. Authentication

### `POST /api/register/`
Creates a new user account (`api.User`) and returns an auth token.
- **Auth**: Public
- **Body**: `{ "full_name": "...", "email": "...", "contact": "...", "password": "..." }`
- **Response (`201 Created`)**: `{ "message": "...", "token": "...", "user": { "id", "email", "full_name", "contact", "is_superuser", "is_staff" } }`

### `POST /api/login/`
Authenticates with email & password and issues a fresh DRF token.
- **Auth**: Public
- **Body**: `{ "email": "...", "password": "..." }`
- **Response (`200 OK`)**: `{ "message": "...", "token": "...", "user": { ... } }`

### `POST /api/logout/`
Deletes the current user's DRF token.
- **Auth**: Required (`IsAuthenticated`)
- **Response (`200 OK`)**: `{ "message": "Logout successful!" }`

---

## 2. Menu, Search & Filters

### `GET /api/categories/`
Lists all menu dishes (`Category` model) with image URLs and metadata.
- **Auth**: Public
- **Response (`200 OK`)**: Array of `{ id, name, price, img, food_category, is_veg, ingredients, description, is_available, prep_time_mins }`

### `POST /api/categories/`
Creates a new dish (`multipart/form-data`).
- **Required fields**: `name`, `price`, `img`
- **Optional fields**: `food_category`, `is_veg`, `ingredients`, `description`, `is_available`, `prep_time_mins`

### `GET /api/product/`
Filtered dish search using `ProductFilter`.
- **Query Params**: `name` (case-insensitive substring), `food_category`, `is_veg` (`true`/`false`), `price_min`, `price_max`, `price`

---

## 3. Cart, Addresses & Orders

### `GET /api/viewcart/` & `POST /api/viewcart/`
Lists authenticated user's cart items or adds/increments a dish (`{ "category": <id>, "quantity": <int> }`).
- **Auth**: Required (`IsAuthenticated`)

### `PUT /api/updatecart/<pk>/` & `DELETE /api/deletecart/<pk>/`
Updates quantity (`{ "quantity": <int >= 1> }`) or removes a cart item owned by the current user.
- **Auth**: Required (`IsAuthenticated`)

### `POST /api/address/` & `GET /api/get_addresses/`
Creates or lists delivery addresses for the authenticated user.
- **Auth**: Required (`IsAuthenticated`)

### `GET /api/Order/` & `POST /api/Order/`
Lists the authenticated user's orders or converts the user's cart into an `Order` + `OrderItem`s, deducting recipe ingredients via `DishIngredient` and clearing the cart.
- **Auth**: Required (`IsAuthenticated`)
- **POST Body (optional)**: `{ "payment_method": "phonepe", "address": <address_id> }`

### `GET /api/allorders/`
Lists all orders (used by the Admin Orders view).

---

## 4. AI Food Recommendations & Preferences

### `GET /api/recommendations/`
Returns hybrid personalized recommendations computed from real `OrderItem` history, `UserPreference`, order co-occurrence, `scikit-learn` TF-IDF cosine similarity, and catalog popularity.
- **Auth**: Optional (personalizes when authenticated)
- **Query Params**: `limit` (default `6`), `dietary` (`all`|`veg`|`non_veg`), `max_budget`, `food_category`
- **Response (`200 OK`)**: `{ personalized, based_on_orders_count, preferences_applied, ai_summary, recommendations: [{ dish, score, reason, order_count }], popular_dishes: [{ dish, order_count }] }`

### `GET /api/recommendations/similar/<pk>/`
Returns AI-matched similar dishes for dish `<pk>`.
- **Auth**: Public
- **Query Params**: `limit` (default `4`)
- **Response (`200 OK`)**: `{ dish, similar_dishes: [{ dish, similarity_score, reason }] }`

### `GET, PUT, PATCH /api/preferences/`
Reads or updates the authenticated customer's `UserPreference` (`dietary_preference`, `favorite_categories`, `spice_level`, `max_budget`).
- **Auth**: Required (`IsAuthenticated`)

---

## 5. AI Restaurant Chatbot

### `POST /api/chatbot/`
Answers questions about available dishes, vegetarian options, budget filters (e.g. under ₹200), popular dishes, dish ingredients, restaurant timings/offers, and personal order status.
- **Auth**: Optional (order status queries require authentication and are strictly scoped to `request.user`)
- **Body**: `{ "message": "What dishes are vegetarian?", "history": [{ "role": "user"|"assistant", "text": "..." }] }`
- **Response (`200 OK`)**: `{ "reply": "...", "source": "gemini"|"database", "matched_dishes": [...], "suggestions": [...] }`

---

## 6. Customer Reviews & AI Sentiment Analysis

### `GET /api/reviews/` & `POST /api/reviews/`
Lists reviews (supports `?category=<id>&sentiment=Positive|Neutral|Negative`) or submits a new review. On `POST`, AI sentiment analysis classifies `Positive` / `Negative` / `Neutral`, scores polarity (`-1.0` to `1.0`), and extracts `key_topics`.
- **Auth**: Public for `GET`; `IsAuthenticated` for `POST`
- **POST Body**: `{ "rating": 1..5, "comment": "...", "category": <id (optional)>, "order": <id (optional)> }`

---

## 7. Admin Analytics, Sales Prediction & Smart Inventory

All `/api/admin/...` endpoints and `/api/dayprofits/` require `IsAdminUser`.

### `PATCH /api/admin/orders/<pk>/status/`
Updates an order's live status (`Pending`, `Confirmed`, `Preparing`, `Out for Delivery`, `Delivered`, `Cancelled`).

### `GET /api/admin/sales-prediction/`
Returns KPIs (`total_revenue`, `total_orders`, `active_customers`, `avg_order_value`), daily/weekly/monthly revenue breakdowns, top-selling dishes, 7-day `scikit-learn` Ridge sales forecast, per-dish 7-day demand forecast, and AI business insights.
- **Query Params**: `days` (`1..30`, default `7`)

### `GET /api/admin/review-analytics/`
Returns sentiment counts & percentages, average rating, daily satisfaction trend, frequently mentioned complaints, improvement suggestions, and recent reviews.

### `GET /api/admin/inventory/`
Returns ingredient stock levels, 7-day projected usage (combining `DishIngredient` recipes + `sales_prediction`), days remaining, low-stock alerts, restocking recommendations, linked recipes, and recent `StockLog` entries.

### `POST /api/admin/inventory/ingredients/`
Creates a new `Ingredient` (`{ name, unit, current_stock, reorder_threshold, cost_per_unit }`).

### `POST /api/admin/inventory/ingredients/<pk>/restock/`
Adds stock (`{ quantity, reason }`) and logs a `StockLog` entry.

### `GET, POST /api/admin/inventory/recipes/`
Lists or creates/updates `DishIngredient` mappings (`{ category, ingredient, quantity_required }`).

### Legacy Analytics Endpoints
- `GET /api/dayprofits/` (`IsAdminUser`)
- `GET /api/weekprofits/`
- `GET /api/monthprofits/`
- `GET /api/orders-by-day/<YYYY-MM-DD>/`
- `GET /api/orders-by-week/<YYYY-Www>/`
- `GET /api/orders-by-month/<YYYY-MM>/`
