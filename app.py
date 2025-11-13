from flask import Flask, request
from flask_sqlalchemy import SQLAlchemy
from decimal import Decimal
from datetime import datetime, timedelta
from sqlalchemy import func
from models import db, Product, Warehouse, Inventory, Sale, Supplier, SupplierProduct

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///stockflow.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db.init_app(app)

@app.route('/api/products', methods=['POST'])
def create_product():
    data = request.get_json() or {}
    required = ['name', 'sku', 'price', 'warehouse_id', 'initial_quantity']
    for field in required:
        if field not in data:
            return {"error": f"{field} is required"}, 400
    try:
        price_val = Decimal(str(data['price']))
        if price_val < 0:
            return {"error": "Price cannot be negative"}, 400
    except Exception:
        return {"error": "Invalid price"}, 400
    try:
        initial_qty = int(data['initial_quantity'])
        if initial_qty < 0:
            return {"error": "Initial quantity cannot be negative"}, 400
    except Exception:
        return {"error": "Invalid initial_quantity"}, 400
    existing = Product.query.filter_by(sku=data['sku']).first()
    if existing:
        return {"error": "SKU already exists"}, 409
    warehouse = Warehouse.query.get(data['warehouse_id'])
    if not warehouse:
        return {"error": "Warehouse does not exist"}, 404
    try:
        with db.session.begin():
            product = Product(
                name=data['name'],
                sku=data['sku'],
                price=price_val
            )
            db.session.add(product)
            db.session.flush()
            inventory = Inventory(
                product_id=product.id,
                warehouse_id=data['warehouse_id'],
                quantity=initial_qty
            )
            db.session.add(inventory)
        return {"message": "Product created", "product_id": product.id}, 201
    except Exception as e:
        db.session.rollback()
        print("create_product error:", e)
        return {"error": "Unable to create product"}, 500

@app.route('/api/companies/<int:company_id>/alerts/low-stock', methods=['GET'])
def low_stock_alerts(company_id):
    recent_sales_days = int(request.args.get('recent_days', 30))
    sales_window_days = int(request.args.get('sales_window_days', 30))
    now = datetime.utcnow()
    recent_cutoff = now - timedelta(days=recent_sales_days)
    window_cutoff = now - timedelta(days=sales_window_days)
    warehouses = Warehouse.query.filter_by(company_id=company_id).all()
    if not warehouses:
        return {"alerts": [], "total_alerts": 0}, 200
    warehouse_ids = [w.id for w in warehouses]
    recent_products_q = (
        db.session.query(Sale.product_id)
        .filter(
            Sale.company_id == company_id,
            Sale.sold_at >= recent_cutoff
        )
        .group_by(Sale.product_id)
        .subquery()
    )
    rows = (
        db.session.query(
            Inventory.product_id,
            Inventory.warehouse_id,
            Inventory.quantity,
            Product.name.label('product_name'),
            Product.sku.label('sku'),
            Product.low_stock_threshold.label('threshold'),
            Warehouse.name.label('warehouse_name')
        )
        .join(Product, Product.id == Inventory.product_id)
        .join(Warehouse, Warehouse.id == Inventory.warehouse_id)
        .filter(Inventory.warehouse_id.in_(warehouse_ids))
        .filter(Inventory.product_id.in_(recent_products_q))
        .filter(Inventory.quantity < func.coalesce(Product.low_stock_threshold, 0))
        .all()
    )
    alerts = []
    for r in rows:
        total_sold = (
            db.session.query(func.coalesce(func.sum(Sale.quantity), 0))
            .filter(
                Sale.company_id == company_id,
                Sale.product_id == r.product_id,
                Sale.sold_at >= window_cutoff
            )
            .scalar()
        ) or 0
        avg_daily = (total_sold / sales_window_days) if sales_window_days > 0 else 0
        days_until_stockout = int(r.quantity / avg_daily) if avg_daily > 0 else None
        supplier_row = (
            db.session.query(Supplier)
            .join(SupplierProduct, SupplierProduct.supplier_id == Supplier.id)
            .filter(SupplierProduct.product_id == r.product_id)
            .order_by(Supplier.lead_time_days.asc())
            .first()
        )
        supplier = None
        if supplier_row:
            supplier = {
                "id": supplier_row.id,
                "name": supplier_row.name,
                "contact_email": supplier_row.contact_email
            }
        alerts.append({
            "product_id": r.product_id,
            "product_name": r.product_name,
            "sku": r.sku,
            "warehouse_id": r.warehouse_id,
            "warehouse_name": r.warehouse_name,
            "current_stock": int(r.quantity),
            "threshold": int(r.threshold or 0),
            "days_until_stockout": days_until_stockout,
            "supplier": supplier
        })
    return {"alerts": alerts, "total_alerts": len(alerts)}, 200

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=True)
