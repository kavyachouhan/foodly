from datetime import datetime, timedelta
from bson import ObjectId
from pymongo import MongoClient
import random

client = MongoClient("mongodb://localhost:27017")
db = client["food_ordering"]

menu = db.menu_items
coupons = db.coupons
users = db.users
orders = db.orders
branches = db.branches

menu.delete_many({})
coupons.delete_many({})
users.delete_many({})
orders.delete_many({})
branches.delete_many({})

b_id = branches.insert_one({"name": "Main Branch", "city": "Mumbai"}).inserted_id

items = [
    {"name": "Margherita Pizza", "category": "Pizza", "price": 249.0, "available": True, "popularity": 90},
    {"name": "Farmhouse Pizza", "category": "Pizza", "price": 329.0, "available": True, "popularity": 82},
    {"name": "Veg Burger", "category": "Burger", "price": 149.0, "available": True, "popularity": 75},
    {"name": "Paneer Wrap", "category": "Wraps", "price": 179.0, "available": True, "popularity": 60},
    {"name": "French Fries", "category": "Sides", "price": 99.0, "available": True, "popularity": 88},
    {"name": "Brownie", "category": "Dessert", "price": 129.0, "available": True, "popularity": 50},
]
menu_ids = menu.insert_many(items).inserted_ids

coupons.insert_many([
    {"code": "WELCOME50", "discount_type": "flat", "amount": 50, "min_order": 200, "active": True},
    {"code": "SAVE10", "discount_type": "percent", "percent": 10, "min_order": 0, "active": True},
])

uids = users.insert_many([
    {"name": "Kavya", "email": "kavya@example.com", "created_at": datetime.utcnow()},
    {"name": "Aliasgar", "email": "aliasgar@example.com", "created_at": datetime.utcnow()},
    {"name": "Bhadra", "email": "bhadra@example.com", "created_at": datetime.utcnow()},
]).inserted_ids

# Create 14 days of dummy orders
now = datetime.utcnow()
for d in range(14):
    day = now - timedelta(days=d)
    for _ in range(random.randint(1, 5)):
        user_id = random.choice(uids)
        pick = random.sample(menu_ids, k=random.randint(1, 3))
        order_items = []
        subtotal = 0.0
        for pid in pick:
            it = menu.find_one({"_id": pid})
            qty = random.randint(1, 3)
            line = it["price"] * qty
            subtotal += line
            order_items.append({
                "item_id": pid,
                "name": it["name"],
                "price": it["price"],
                "qty": qty,
                "line_total": line
            })
        discount = 0.0
        tax = (subtotal - discount) * 0.05
        total = subtotal - discount + tax
        orders.insert_one({
            "user_id": user_id,
            "items": order_items,
            "subtotal": subtotal,
            "discount": discount,
            "tax": tax,
            "total": total,
            "coupon": None,
            "status": "placed",
            "created_at": day,
            "branch_id": b_id
        })

print("Seeded!")