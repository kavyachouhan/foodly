import os
from datetime import datetime, timedelta
from decimal import Decimal
from bson import ObjectId
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, jsonify, flash
)
from pymongo import MongoClient, ASCENDING, DESCENDING, TEXT
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET", "dev-secret")

client = MongoClient(os.getenv("MONGODB_URI", "mongodb://localhost:27017"))
db = client[os.getenv("DB_NAME", "food_ordering")]

# --- Collections ---
users = db.users
menu = db.menu_items
orders = db.orders
coupons = db.coupons
branches = db.branches

# --- Indexes (run once at startup) ---
def ensure_indexes():
    menu.create_index([("name", TEXT), ("category", TEXT)], name="menu_text")
    menu.create_index([("category", ASCENDING)])
    orders.create_index([("created_at", DESCENDING)])
    orders.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])
    coupons.create_index([("code", ASCENDING)], unique=True)
    branches.create_index([("name", ASCENDING)], unique=True)

ensure_indexes()

# --- Helpers ---

def sanitize_for_bson(x):
    if isinstance(x, dict):
        return {k: sanitize_for_bson(v) for k, v in x.items()}
    if isinstance(x, list):
        return [sanitize_for_bson(v) for v in x]
    if isinstance(x, Decimal):
        return float(x)
    return x

def to_decimal(x):
    return Decimal(str(x))

def get_cart():
    return session.setdefault("cart", {})  # {item_id: qty}

def save_cart(cart):
    session["cart"] = cart
    session.modified = True

def price_after_coupon(subtotal, code):
    if not code:
        return subtotal, 0
    c = coupons.find_one({"code": code, "active": True})
    if not c:
        return subtotal, 0
    if c.get("min_order") and to_decimal(subtotal) < to_decimal(c["min_order"]):
        return subtotal, 0
    discount = Decimal("0")
    if c["discount_type"] == "flat":
        discount = to_decimal(c["amount"])
    elif c["discount_type"] == "percent":
        discount = to_decimal(subtotal) * (to_decimal(c["percent"]) / Decimal(100))
    total = max(Decimal("0"), to_decimal(subtotal) - discount)
    return total, discount

# --- PUBLIC PAGES ---
@app.get("/")
def home():
    q = request.args.get("q", "").strip()
    category = request.args.get("category", "").strip()
    filt = {"available": True}
    if category:
        filt["category"] = category
    if q:
        filt["$text"] = {"$search": q}
    items = list(menu.find(filt).sort([("popularity", DESCENDING), ("name", ASCENDING)]))
    cats = sorted(set(x["category"] for x in menu.find({}, {"category": 1})))
    return render_template("menu.html", items=items, cats=cats, q=q, category=category)

@app.post("/cart/add")
def cart_add():
    item_id = request.form.get("item_id")
    qty = int(request.form.get("qty", 1))
    if not menu.find_one({"_id": ObjectId(item_id), "available": True}):
        flash("Item not found or unavailable.", "error")
        return redirect(url_for("home"))
    cart = get_cart()
    cart[item_id] = cart.get(item_id, 0) + qty
    save_cart(cart)
    flash("Added to cart!", "success")
    return redirect(request.referrer or url_for("home"))

@app.post("/cart/update")
def cart_update():
    cart = get_cart()
    for item_id, qty_str in request.form.items():
        if item_id.startswith("qty_"):
            _id = item_id.split("qty_")[1]
            qty = max(0, int(qty_str))
            if qty == 0:
                cart.pop(_id, None)
            else:
                cart[_id] = qty
    save_cart(cart)
    flash("Cart updated.", "success")
    return redirect(url_for("view_cart"))

@app.get("/cart")
def view_cart():
    cart = get_cart()
    ids = [ObjectId(k) for k in cart.keys()]
    items = list(menu.find({"_id": {"$in": ids}})) if ids else []
    lines = []
    subtotal = Decimal("0")
    for it in items:
        qty = cart[str(it["_id"])]
        line_total = to_decimal(it["price"]) * qty
        subtotal += line_total
        lines.append({"item": it, "qty": qty, "line_total": line_total})
    coupon_code = session.get("coupon_code", "")
    total_after, discount = price_after_coupon(subtotal, coupon_code)
    tax = (total_after * Decimal("0.05"))  # 5% GST (example)
    grand = total_after + tax
    return render_template("cart.html",
                           lines=lines, subtotal=subtotal,
                           coupon_code=coupon_code,
                           discount=discount, tax=tax, grand=grand)

@app.post("/cart/apply-coupon")
def apply_coupon():
    code = request.form.get("coupon", "").upper().strip()
    session["coupon_code"] = code
    return redirect(url_for("view_cart"))

@app.post("/checkout")
def checkout():
    cart = get_cart()
    if not cart:
        flash("Your cart is empty.", "error")
        return redirect(url_for("home"))

    ids = [ObjectId(k) for k in cart.keys()]
    items = list(menu.find({"_id": {"$in": ids}}))
    # In a real app, use current logged-in user
    user = users.find_one({"email": "demo@user.com"}) or users.insert_one({
        "name": "Demo User", "email": "demo@user.com", "created_at": datetime.utcnow()
    })

    if isinstance(user, dict):
        user_id = user["_id"]
    else:
        user_id = user.inserted_id

    order_items = []
    subtotal = Decimal("0")
    for it in items:
        qty = cart[str(it["_id"])]
        line_total = to_decimal(it["price"]) * qty  # Decimal for math
        subtotal += line_total
        order_items.append({
            "item_id": it["_id"],
            "name": it["name"],
            # ⬇️ store as floats (NOT Decimal) to satisfy BSON
            "price": float(it["price"]),
            "qty": qty,
            "line_total": float(line_total),
        })


    total_after, discount = price_after_coupon(subtotal, session.get("coupon_code"))
    tax = (total_after * Decimal("0.05"))
    total = total_after + tax

    # Optional: pick a branch (first one)
    branch = branches.find_one({}) or {"_id": None}

    order_doc = {
        "user_id": user_id,
        "items": order_items,                 # already float values
        "subtotal": float(subtotal),
        "discount": float(discount),
        "tax": float(tax),
        "total": float(total),
        "coupon": session.get("coupon_code", None),
        "status": "placed",
        "created_at": datetime.utcnow(),
        "branch_id": branch["_id"]
    }
    order_doc = sanitize_for_bson(order_doc)  # <-- safety net
    res = orders.insert_one(order_doc)

    # Clear cart & coupon
    session["cart"] = {}
    session["coupon_code"] = ""
    flash(f"Order placed! ID: {res.inserted_id}", "success")
    return redirect(url_for("home"))

# --- ADMIN: Analytics with MongoDB Aggregations ---
@app.get("/admin")
def admin_dashboard():
    # Summary numbers
    today = datetime.utcnow().date()
    start = datetime.combine(today - timedelta(days=6), datetime.min.time())  # last 7 days
    end = datetime.combine(today + timedelta(days=1), datetime.min.time())

    summary = orders.aggregate([
        {"$match": {"created_at": {"$gte": start, "$lt": end}}},
        {"$group": {
            "_id": None,
            "orders": {"$sum": 1},
            "revenue": {"$sum": "$total"}
        }}
    ])
    summary = next(summary, {"orders": 0, "revenue": 0})

    # Revenue by day (time-series)
    rev_by_day = list(orders.aggregate([
        {"$match": {"created_at": {"$gte": start, "$lt": end}}},
        {"$group": {
            "_id": {"$dateToString": {"format": "%Y-%m-%d", "date": "$created_at"}},
            "revenue": {"$sum": "$total"},
            "count": {"$sum": 1}
        }},
        {"$sort": {"_id": 1}}
    ]))

    # Top selling items (unwind + group)
    top_items = list(orders.aggregate([
        {"$unwind": "$items"},
        {"$group": {
            "_id": "$items.item_id",
            "name": {"$first": "$items.name"},
            "qty_sold": {"$sum": "$items.qty"},
            "revenue": {"$sum": "$items.line_total"}
        }},
        {"$sort": {"qty_sold": -1}},
        {"$limit": 10}
    ]))

    # Inactive customers (no orders in last 30 days)
    since = datetime.utcnow() - timedelta(days=30)
    active_user_ids = orders.distinct("user_id", {"created_at": {"$gte": since}})
    inactive_customers = list(users.find(
        {"_id": {"$nin": active_user_ids}}, {"name": 1, "email": 1}
    ).limit(10))

    return render_template("admin_dashboard.html",
                           summary=summary,
                           rev_by_day=rev_by_day,
                           top_items=top_items,
                           inactive_customers=inactive_customers)

# Admin API (JSON) for charts or external use
@app.get("/admin/api/revenue")
def api_revenue():
    days = int(request.args.get("days", 7))
    start = datetime.utcnow() - timedelta(days=days-1)
    pipeline = [
        {"$match": {"created_at": {"$gte": start}}},
        {"$group": {
            "_id": {"$dateToString": {"format": "%Y-%m-%d", "date": "$created_at"}},
            "revenue": {"$sum": "$total"},
            "count": {"$sum": 1}
        }},
        {"$sort": {"_id": 1}}
    ]
    return jsonify(list(orders.aggregate(pipeline)))

@app.get("/health")
def health():
    return {"ok": True}

if __name__ == "__main__":
    app.run(debug=True)