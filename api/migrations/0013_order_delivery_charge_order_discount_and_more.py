from django.db import migrations, models


def _apply_0013_tidb_safe(apps, schema_editor):
    conn = schema_editor.connection
    introspection = conn.introspection

    Order = apps.get_model('api', 'Order')
    OrderItem = apps.get_model('api', 'OrderItem')

    with conn.cursor() as cur:
        order_cols = {
            col.name for col in introspection.get_table_description(cur, Order._meta.db_table)
        }
        order_item_cols = {
            col.name for col in introspection.get_table_description(cur, OrderItem._meta.db_table)
        }

    plain_order_fields = [
        'delivery_charge',
        'discount',
        'order_notes',
        'payment_status',
        'razorpay_order_id',
        'razorpay_payment_id',
        'razorpay_signature',
        'subtotal',
        'tax',
    ]
    for fname in plain_order_fields:
        if fname not in order_cols:
            schema_editor.add_field(Order, Order._meta.get_field(fname))

    if 'order_number' not in order_cols:
        if conn.vendor == 'mysql':
            schema_editor.execute("ALTER TABLE `api_order` ADD COLUMN `order_number` varchar(32) NULL")
            schema_editor.execute("CREATE UNIQUE INDEX `api_order_order_number_uniq` ON `api_order` (`order_number`)")
        else:
            schema_editor.add_field(Order, Order._meta.get_field('order_number'))

    if 'unit_price' not in order_item_cols:
        schema_editor.add_field(OrderItem, OrderItem._meta.get_field('unit_price'))


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ('api', '0012_alter_category_img'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.AddField(
                    model_name='order',
                    name='delivery_charge',
                    field=models.DecimalField(decimal_places=2, default=0, max_digits=8),
                ),
                migrations.AddField(
                    model_name='order',
                    name='discount',
                    field=models.DecimalField(decimal_places=2, default=0, max_digits=8),
                ),
                migrations.AddField(
                    model_name='order',
                    name='order_notes',
                    field=models.TextField(blank=True, default=''),
                ),
                migrations.AddField(
                    model_name='order',
                    name='order_number',
                    field=models.CharField(blank=True, max_length=32, null=True, unique=True),
                ),
                migrations.AddField(
                    model_name='order',
                    name='payment_status',
                    field=models.CharField(choices=[('Pending', 'Pending'), ('Paid', 'Paid'), ('Failed', 'Failed'), ('Refunded', 'Refunded')], default='Pending', max_length=30),
                ),
                migrations.AddField(
                    model_name='order',
                    name='razorpay_order_id',
                    field=models.CharField(blank=True, default='', max_length=100),
                ),
                migrations.AddField(
                    model_name='order',
                    name='razorpay_payment_id',
                    field=models.CharField(blank=True, default='', max_length=100),
                ),
                migrations.AddField(
                    model_name='order',
                    name='razorpay_signature',
                    field=models.CharField(blank=True, default='', max_length=255),
                ),
                migrations.AddField(
                    model_name='order',
                    name='subtotal',
                    field=models.DecimalField(decimal_places=2, default=0, max_digits=10),
                ),
                migrations.AddField(
                    model_name='order',
                    name='tax',
                    field=models.DecimalField(decimal_places=2, default=0, max_digits=8),
                ),
                migrations.AddField(
                    model_name='orderitem',
                    name='unit_price',
                    field=models.DecimalField(blank=True, decimal_places=2, max_digits=8, null=True),
                ),
            ],
        ),
        migrations.RunPython(
            _apply_0013_tidb_safe,
            migrations.RunPython.noop,
            atomic=False,
        ),
    ]
