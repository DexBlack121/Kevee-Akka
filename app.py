import os
import io
import json
import socket
import qrcode
import requests
from functools import wraps
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash, send_file, session
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from PIL import Image, ImageOps
from dotenv import load_dotenv
from models import db, Usuario, Producto, Pedido, Sugerencia

# Librerías para Exportar
import openpyxl
from openpyxl.styles import Font
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

load_dotenv()

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'dev-key')
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///catalogo.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = 'static/img/productos'
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024

PAYPAL_CLIENT_ID = os.getenv('PAYPAL_CLIENT_ID', '').strip()
PAYPAL_CLIENT_SECRET = os.getenv('PAYPAL_CLIENT_SECRET', '').strip()
PAYPAL_ENV = os.getenv('PAYPAL_ENV', 'sandbox').strip()
PAYPAL_BASE_URL = (
    "https://api-m.sandbox.paypal.com"
    if PAYPAL_ENV.lower() != "live"
    else "https://api-m.paypal.com"
)
MP_ACCESS_TOKEN = os.getenv('MP_ACCESS_TOKEN', '').strip()
app.config['PAYPAL_CLIENT_ID'] = PAYPAL_CLIENT_ID

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
db.init_app(app)

login_manager = LoginManager(app)
login_manager.login_view = 'login'


class SessionUser(UserMixin):
    def __init__(self, user_id, username, rol):
        self.id = user_id
        self.username = username
        self.rol = rol


@login_manager.user_loader
def load_user(user_id):
    if user_id == 'admin:1':
        return SessionUser('admin:1', os.getenv('ADMIN_USER', 'Admin'), 'administrador')
    if user_id.startswith('cliente:'):
        try:
            uid = int(user_id.split(':', 1)[1])
            u = Usuario.query.get(uid)
            if u:
                return SessionUser(f'cliente:{u.id}', u.username, 'cliente')
        except ValueError:
            return None
    return None


def admin_required(f):
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if getattr(current_user, 'rol', None) != 'administrador':
            flash('Acceso exclusivo para administradores.', 'error')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated


def procesar_imagen(archivo):
    nombre = secure_filename(archivo.filename)
    ruta = os.path.join(app.config['UPLOAD_FOLDER'], nombre)
    archivo.save(ruta)
    img = Image.open(ruta).convert('RGB')
    img = ImageOps.fit(img, (800, 800), Image.LANCZOS)
    img.save(ruta, optimize=True, quality=85)
    return nombre


def obtener_ip_local():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
    except Exception:
        ip = '127.0.0.1'
    finally:
        s.close()
    return ip


def mostrar_acceso_movil(puerto=5000):
    mi_ip = obtener_ip_local()
    url_local = f"http://{mi_ip}:{puerto}"

    print("\n" + "=" * 50)
    print(f"🚀 Servidor corriendo en: {url_local}")
    print("=" * 50)

    qr = qrcode.QRCode()
    qr.add_data(url_local)
    qr.make(fit=True)

    print("\n📸 Escanea este código QR desde tu celular (misma red Wi-Fi):\n")
    qr.print_ascii(invert=True)
    print(f"\n🔗 Link directo: {url_local}\n")


def generar_qr_archivo(puerto=5000, nombre_archivo="qr_acceso.png"):
    mi_ip = obtener_ip_local()
    url_local = f"http://{mi_ip}:{puerto}"

    carpeta_static = app.static_folder or "static"
    os.makedirs(carpeta_static, exist_ok=True)
    ruta_archivo = os.path.join(carpeta_static, nombre_archivo)

    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=10,
        border=4,
    )
    qr.add_data(url_local)
    qr.make(fit=True)

    img = qr.make_image(fill_color="black", back_color="white")
    img.save(ruta_archivo)
    print(f"🖼️ QR guardado en: {ruta_archivo} -> {url_local}")


def _calcular_total_carrito(carrito):
    return round(sum(float(item['precio']) * int(item['cantidad']) for item in carrito), 2)


def _formatear_cliente_pedido(cliente_info, metodo_etiqueta):
    nombre = (cliente_info.get('nombre') or '').strip()
    if not nombre and current_user.is_authenticated:
        nombre = current_user.username
    if not nombre:
        nombre = "Cliente Web"
    return f"{nombre} ({metodo_etiqueta})" if metodo_etiqueta else nombre


def _extraer_cliente_y_items(pedido):
    """Recupera cliente_info y carrito desde detalles_json."""
    try:
        raw = json.loads(pedido.detalles_json)
        if isinstance(raw, dict):
            return raw.get("cliente_info") or {}, raw.get("items") or []
        if isinstance(raw, list):
            return {}, raw
    except Exception:
        pass
    return {}, []


def _obtener_token_paypal():
    if not PAYPAL_CLIENT_ID or not PAYPAL_CLIENT_SECRET:
        raise RuntimeError("Faltan PAYPAL_CLIENT_ID o PAYPAL_CLIENT_SECRET en el entorno.")

    resp = requests.post(
        f"{PAYPAL_BASE_URL}/v1/oauth2/token",
        auth=(PAYPAL_CLIENT_ID, PAYPAL_CLIENT_SECRET),
        data={"grant_type": "client_credentials"},
        timeout=15,
    )
    if not resp.ok:
        raise RuntimeError(f"PayPal OAuth ({resp.status_code}): {resp.text}")
    return resp.json()["access_token"]


def enviar_factura_correo(pedido, cliente_info, items_carrito, metodo_pago="PayPal"):
    formspree_url = (os.getenv('FORMSPREE_FACTURA_URL') or '').strip()
    if not formspree_url:
        print(f"[Factura #{pedido.id}] Omitida: falta FORMSPREE_FACTURA_URL en .env.")
        return False

    nombre_cliente = (cliente_info.get('nombre') or 'Cliente').strip()
    correo_cliente = (cliente_info.get('email') or 'No especificado').strip()
    telefono_cliente = (cliente_info.get('telefono') or 'No especificado').strip()
    direccion_cliente = (cliente_info.get('direccion') or 'No especificada').strip()
    fecha_emision = datetime.now().strftime('%d/%m/%Y %H:%M')

    lineas_productos = []
    for item in items_carrito:
        nombre = item.get('nombre', 'Producto')
        cantidad = int(item.get('cantidad', 1))
        precio = float(item.get('precio', 0))
        subtotal = cantidad * precio
        lineas_productos.append(f"- {cantidad}x {nombre} (${precio:,.2f} c/u) = ${subtotal:,.2f} MXN")

    resumen_texto = (
        f"FACTURA / COMPROBANTE DE COMPRA #{pedido.id} · Këvee Akka\n"
        f"Fecha: {fecha_emision}\n"
        f"Estado: {pedido.estado}\n"
        f"Método de pago: {metodo_pago}\n\n"
        f"DATOS DEL CLIENTE:\n"
        f"Nombre: {nombre_cliente}\n"
        f"Correo: {correo_cliente}\n"
        f"Teléfono: {telefono_cliente}\n"
        f"Dirección: {direccion_cliente}\n\n"
        f"PRODUCTOS:\n" + "\n".join(lineas_productos) + "\n\n"
        f"TOTAL PAGADO: ${float(pedido.total):,.2f} MXN"
    )

    payload = {
        "_subject": f"Nueva compra #{pedido.id} · {nombre_cliente} (${float(pedido.total):,.2f} MXN)",
        "email": correo_cliente,
        "folio_pedido": f"#{pedido.id}",
        "fecha": fecha_emision,
        "cliente": nombre_cliente,
        "telefono": telefono_cliente,
        "direccion": direccion_cliente,
        "metodo_pago": metodo_pago,
        "estado": pedido.estado,
        "total": f"${float(pedido.total):,.2f} MXN",
        "detalle_factura": resumen_texto,
    }

    try:
        resp = requests.post(
            formspree_url,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=15,
        )
        if resp.ok:
            print(f"[Factura #{pedido.id}] Enviada vía Formspree correctamente.")
            return True
        print(f"[Factura #{pedido.id}] Formspree respondió ({resp.status_code}): {resp.text}")
        return False
    except Exception as e:
        print(f"[Factura #{pedido.id}] Error al conectar con Formspree: {e}")
        return False


# ---------- RUTAS PÚBLICAS ----------
@app.route('/')
def index():
    cat = request.args.get('cat')
    q = request.args.get('q', '')
    query = Producto.query
    if cat:
        query = query.filter_by(categoria=cat)
    if q:
        query = query.filter(Producto.nombre.ilike(f'%{q}%'))
    productos = query.order_by(Producto.creado.desc()).all()
    categorias = [c[0] for c in db.session.query(Producto.categoria).distinct().all() if c[0]]
    return render_template(
        'index.html',
        productos=productos,
        categorias=categorias,
        cat=cat,
        formspree_url=os.getenv('FORMSPREE_FACTURA_URL', '').strip(),
    )


@app.route('/producto/<int:id>')
def producto(id):
    p = Producto.query.get_or_404(id)
    return render_template('producto.html', p=p)


@app.route('/api/guardar_pedido', methods=['POST'])
def guardar_pedido():
    data = request.get_json() or {}
    carrito = data.get('carrito') or []
    if not carrito:
        return {"status": "error"}, 400

    total = _calcular_total_carrito(carrito)
    nombre_enviado = (data.get('cliente') or '').strip()
    metodo_pago = (data.get('metodo_pago') or '').strip()

    if nombre_enviado:
        nombre_cliente = f"{nombre_enviado} ({metodo_pago})" if metodo_pago else nombre_enviado
    elif current_user.is_authenticated:
        nombre_cliente = current_user.username
    else:
        nombre_cliente = "Cliente Web"

    nuevo_pedido = Pedido(
        cliente=nombre_cliente,
        detalles_json=json.dumps(carrito),
        total=total
    )
    db.session.add(nuevo_pedido)
    db.session.commit()
    return {"status": "ok", "pedido_id": nuevo_pedido.id}


@app.route('/api/paypal/create-order', methods=['POST'])
def paypal_create_order():
    data = request.get_json() or {}
    carrito = data.get('carrito') or []
    if not carrito:
        return {"error": "El carrito está vacío."}, 400

    total = _calcular_total_carrito(carrito)
    try:
        token = _obtener_token_paypal()
        resp = requests.post(
            f"{PAYPAL_BASE_URL}/v2/checkout/orders",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            json={
                "intent": "CAPTURE",
                "purchase_units": [
                    {
                        "description": "Pedido Këvee Akka",
                        "amount": {
                            "currency_code": "MXN",
                            "value": f"{total:.2f}",
                        },
                    }
                ],
            },
            timeout=15,
        )
        if not resp.ok:
            print("Error PayPal create-order:", resp.status_code, resp.text)
            return {"error": f"PayPal ({resp.status_code}): {resp.text}"}, 400
        order = resp.json()
        return {"id": order["id"]}
    except Exception as e:
        print("Excepción PayPal create-order:", e)
        return {"error": str(e)}, 500


@app.route('/api/paypal/capture-order', methods=['POST'])
def paypal_capture_order():
    data = request.get_json() or {}
    order_id = data.get('orderID')
    carrito = data.get('carrito') or []
    cliente_info = data.get('cliente_info') or {}
    metodo_etiqueta = data.get('metodo_etiqueta') or 'PayPal'

    if not order_id:
        return {"error": "Falta orderID"}, 400

    try:
        token = _obtener_token_paypal()
        resp = requests.post(
            f"{PAYPAL_BASE_URL}/v2/checkout/orders/{order_id}/capture",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            timeout=15,
        )
        if not resp.ok:
            print("Error PayPal capture-order:", resp.status_code, resp.text)
            return {"error": f"PayPal ({resp.status_code}): {resp.text}"}, 400

        capture_data = resp.json()
        if capture_data.get("status") == "COMPLETED":
            total = _calcular_total_carrito(carrito)
            nuevo_pedido = Pedido(
                cliente=_formatear_cliente_pedido(cliente_info, metodo_etiqueta),
                detalles_json=json.dumps({
                    "items": carrito,
                    "cliente_info": cliente_info,
                    "paypal_order_id": order_id,
                }),
                total=total,
                estado="Pagado",
            )
            db.session.add(nuevo_pedido)
            db.session.commit()

            factura_enviada = enviar_factura_correo(
                nuevo_pedido,
                cliente_info,
                carrito,
                metodo_pago=metodo_etiqueta,
            )
            return {
                "status": "COMPLETED",
                "pedido_id": nuevo_pedido.id,
                "factura_enviada": factura_enviada,
            }

        return {"status": capture_data.get("status", "ERROR")}, 400
    except Exception as e:
        print("Excepción PayPal capture-order:", e)
        return {"error": str(e)}, 500


@app.route('/api/mercadopago/crear-preferencia', methods=['POST'])
def mp_crear_preferencia():
    if not MP_ACCESS_TOKEN:
        return {"error": "Falta MP_ACCESS_TOKEN en el entorno."}, 500

    data = request.get_json() or {}
    carrito = data.get('carrito') or []
    cliente_info = data.get('cliente_info') or {}

    if not carrito:
        return {"error": "El carrito está vacío."}, 400

    items_mp = [
        {
            "title": str(item["nombre"]),
            "quantity": int(item["cantidad"]),
            "unit_price": float(item["precio"]),
            "currency_id": "MXN",
        }
        for item in carrito
    ]

    total = _calcular_total_carrito(carrito)
    nuevo_pedido = Pedido(
        cliente=_formatear_cliente_pedido(cliente_info, "MercadoPago"),
        detalles_json=json.dumps({
            "items": carrito,
            "cliente_info": cliente_info,
        }),
        total=total,
        estado="Pendiente MP",
    )
    db.session.add(nuevo_pedido)
    db.session.commit()

    session[f'mp_factura_{nuevo_pedido.id}'] = {
        'cliente_info': cliente_info,
        'carrito': carrito,
    }

    payload_mp = {
        "items": items_mp,
        "payer": {
            "name": (cliente_info.get("nombre") or "").strip(),
            "email": (cliente_info.get("email") or "").strip(),
        },
        "external_reference": str(nuevo_pedido.id),
    }

    url_exito = url_for('mp_pago_exito', _external=True)
    if not any(h in url_exito for h in ("127.0.0.1", "localhost", "192.168.", "10.")):
        payload_mp["back_urls"] = {
            "success": url_exito,
            "failure": url_for('index', _external=True),
            "pending": url_for('index', _external=True),
        }

    try:
        resp = requests.post(
            "https://api.mercadopago.com/checkout/preferences",
            headers={
                "Authorization": f"Bearer {MP_ACCESS_TOKEN}",
                "Content-Type": "application/json",
            },
            json=payload_mp,
            timeout=15,
        )
        if not resp.ok:
            print("Error MercadoPago:", resp.status_code, resp.text)
            return {"error": f"Mercado Pago ({resp.status_code}): {resp.text}"}, 400

        pref = resp.json()
        return {
            "init_point": pref.get("init_point"),
            "sandbox_init_point": pref.get("sandbox_init_point"),
            "pedido_id": nuevo_pedido.id,
        }
    except Exception as e:
        print("Excepción MercadoPago:", e)
        return {"error": str(e)}, 500


@app.route('/pago/mercadopago/exito')
def mp_pago_exito():
    pedido_id = request.args.get('external_reference') or request.args.get('pedido_id')
    status = (request.args.get('status') or request.args.get('collection_status') or '').lower()

    if pedido_id and status == 'approved':
        try:
            pedido = Pedido.query.get(int(pedido_id))
        except ValueError:
            pedido = None

        if pedido and pedido.estado != 'Pagado':
            pedido.estado = 'Pagado'
            db.session.commit()

            datos_sesion = session.pop(f'mp_factura_{pedido.id}', None)
            if datos_sesion:
                cliente_info = datos_sesion.get('cliente_info') or {}
                carrito = datos_sesion.get('carrito') or []
            else:
                cliente_info, carrito = _extraer_cliente_y_items(pedido)

            enviar_factura_correo(
                pedido,
                cliente_info,
                carrito,
                metodo_pago="MercadoPago",
            )
            flash('¡Pago aprobado con éxito! Comprobante enviado correctamente.', 'ok')
            return redirect(url_for('index') + '#catalogo')

    flash('El pago no fue aprobado o aún está pendiente.', 'error')
    return redirect(url_for('index') + '#catalogo')


@app.route('/api/guardar_sugerencia', methods=['GET', 'POST'])
def guardar_sugerencia():
    if request.method == 'POST':
        data = request.get_json(silent=True) or request.form
        email = (data.get('email') or '').strip()
        asunto = (data.get('asunto_producto') or '').strip()
        cuerpo = (data.get('mensaje') or '').strip()

        mensaje_final = f"[{asunto}] {cuerpo}".strip() if asunto else cuerpo

        if email:
            nueva = Sugerencia(email=email, mensaje=mensaje_final)
            db.session.add(nueva)
            db.session.commit()
            if request.is_json:
                return {"status": "ok"}, 200
            flash('¡Gracias! Tu sugerencia o comentario fue enviado.', 'ok')
    return redirect(url_for('index') + '#sugerencias')


# ---------- LOGIN Y REGISTRO ----------
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        usuario = request.form.get('user', '').strip()
        clave = request.form.get('pass', '')
        rol = request.form.get('rol', 'cliente')

        if rol == 'administrador':
            if (usuario == os.getenv('ADMIN_USER') and
                    clave == os.getenv('ADMIN_PASS')):
                login_user(SessionUser('admin:1', usuario, 'administrador'))
                return redirect(url_for('dashboard'))
            flash('Credenciales de administrador incorrectas', 'error')

        elif rol == 'cliente':
            u = Usuario.query.filter_by(username=usuario).first()
            if u and check_password_hash(u.password_hash, clave):
                login_user(SessionUser(f'cliente:{u.id}', u.username, 'cliente'))
                flash(f'¡Bienvenido, {u.username}!', 'ok')
                return redirect(url_for('index') + '#catalogo')
            flash('Usuario o contraseña de cliente incorrectos', 'error')

    return render_template('admin/login.html')


@app.route('/registro', methods=['GET', 'POST'])
def registro():
    if request.method == 'POST':
        usuario = request.form.get('user', '').strip()
        clave = request.form.get('pass', '')
        confirm_clave = request.form.get('confirm_pass', '')

        if not usuario or not clave:
            flash('Completa todos los campos.', 'error')
        elif clave != confirm_clave:
            flash('Las contraseñas no coinciden.', 'error')
        elif usuario == os.getenv('ADMIN_USER') or Usuario.query.filter_by(username=usuario).first():
            flash('Ese nombre de usuario ya está en uso.', 'error')
        else:
            nuevo = Usuario(username=usuario, password_hash=generate_password_hash(clave))
            db.session.add(nuevo)
            db.session.commit()
            login_user(SessionUser(f'cliente:{nuevo.id}', nuevo.username, 'cliente'))
            flash('¡Cuenta creada con éxito!', 'ok')
            return redirect(url_for('index') + '#catalogo')

    return render_template('registro.html')


@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('index'))


# ---------- ADMIN PRODUCTOS ----------
@app.route('/admin')
@admin_required
def dashboard():
    productos = Producto.query.order_by(Producto.creado.desc()).all()
    return render_template('admin/dashboard.html', productos=productos)


@app.route('/admin/nuevo', methods=['GET', 'POST'])
@admin_required
def nuevo_producto():
    if request.method == 'POST':
        imagen = None
        if 'imagen' in request.files and request.files['imagen'].filename:
            imagen = procesar_imagen(request.files['imagen'])
        p = Producto(
            nombre=request.form['nombre'],
            descripcion=request.form['descripcion'],
            precio=float(request.form['precio']),
            categoria=request.form['categoria'],
            imagen=imagen,
            destacado='destacado' in request.form
        )
        db.session.add(p)
        db.session.commit()
        flash('Producto agregado', 'ok')
        return redirect(url_for('dashboard'))
    return render_template('admin/form_producto.html', p=None)


@app.route('/admin/editar/<int:id>', methods=['GET', 'POST'])
@admin_required
def editar_producto(id):
    p = Producto.query.get_or_404(id)
    if request.method == 'POST':
        p.nombre = request.form['nombre']
        p.descripcion = request.form['descripcion']
        p.precio = float(request.form['precio'])
        p.categoria = request.form['categoria']
        p.destacado = 'destacado' in request.form
        if 'imagen' in request.files and request.files['imagen'].filename:
            p.imagen = procesar_imagen(request.files['imagen'])
        db.session.commit()
        flash('Producto actualizado', 'ok')
        return redirect(url_for('dashboard'))
    return render_template('admin/form_producto.html', p=p)


@app.route('/admin/borrar/<int:id>', methods=['POST'])
@admin_required
def borrar_producto(id):
    p = Producto.query.get_or_404(id)
    if p.imagen:
        ruta = os.path.join(app.config['UPLOAD_FOLDER'], p.imagen)
        if os.path.exists(ruta):
            os.remove(ruta)
    db.session.delete(p)
    db.session.commit()
    flash('Producto eliminado', 'ok')
    return redirect(url_for('dashboard'))


# ---------- ADMIN PEDIDOS (CON FILTROS Y EXPORTACIÓN) ----------
@app.route('/admin/pedidos')
@admin_required
def admin_pedidos():
    q = request.args.get('q', '')
    fecha_inicio = request.args.get('fecha_inicio', '')
    fecha_fin = request.args.get('fecha_fin', '')

    query = Pedido.query
    if q:
        query = query.filter(Pedido.cliente.ilike(f'%{q}%'))
    if fecha_inicio:
        query = query.filter(Pedido.fecha >= datetime.strptime(fecha_inicio, '%Y-%m-%d'))
    if fecha_fin:
        fecha_fin_dt = datetime.strptime(fecha_fin, '%Y-%m-%d').replace(hour=23, minute=59, second=59)
        query = query.filter(Pedido.fecha <= fecha_fin_dt)

    pedidos = query.order_by(Pedido.fecha.desc()).all()

    pedidos_parseados = []
    for p in pedidos:
        _, detalles = _extraer_cliente_y_items(p)
        resumen = ", ".join([f"{d['cantidad']}x {d['nombre']}" for d in detalles])
        pedidos_parseados.append({
            'id': p.id, 'cliente': p.cliente, 'fecha': p.fecha,
            'total': p.total, 'resumen': resumen, 'estado': p.estado
        })

    return render_template('admin/pedidos.html', pedidos=pedidos_parseados,
                           q=q, fecha_inicio=fecha_inicio, fecha_fin=fecha_fin)


@app.route('/admin/pedidos/excel')
@admin_required
def exportar_excel():
    pedidos = Pedido.query.order_by(Pedido.fecha.desc()).all()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Pedidos"

    headers = ['ID', 'Fecha', 'Cliente', 'Total', 'Estado', 'Productos (JSON)']
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)

    for p in pedidos:
        ws.append([p.id, p.fecha.strftime('%Y-%m-%d %H:%M'), p.cliente, p.total, p.estado, p.detalles_json])

    for col in ws.columns:
        max_length = 0
        column = col[0].column_letter
        for cell in col:
            try:
                if len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except Exception:
                pass
        ws.column_dimensions[column].width = max_length + 2

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return send_file(output, download_name=f"Pedidos_Keeve_{datetime.now().strftime('%Y%m%d')}.xlsx", as_attachment=True)


@app.route('/admin/pedidos/pdf')
@admin_required
def exportar_pdf():
    pedidos = Pedido.query.order_by(Pedido.fecha.desc()).all()
    buffer = io.BytesIO()
    p = canvas.Canvas(buffer, pagesize=letter)

    p.setFont("Helvetica-Bold", 16)
    p.drawString(50, 750, "Reporte de Pedidos - Këvee Akka")
    p.setFont("Helvetica", 10)
    p.drawString(50, 730, f"Generado el: {datetime.now().strftime('%d/%m/%Y %H:%M')}")

    y = 700
    p.setFont("Helvetica-Bold", 10)
    p.drawString(50, y, "ID")
    p.drawString(100, y, "Fecha")
    p.drawString(220, y, "Cliente")
    p.drawString(380, y, "Total")
    p.drawString(450, y, "Estado")
    y -= 20
    p.setFont("Helvetica", 10)

    for pedido in pedidos:
        if y < 50:
            p.showPage()
            y = 750

        p.drawString(50, y, str(pedido.id))
        p.drawString(100, y, pedido.fecha.strftime('%Y-%m-%d'))
        p.drawString(220, y, pedido.cliente[:30])
        p.drawString(380, y, f"${pedido.total:.2f}")
        p.drawString(450, y, pedido.estado)
        y -= 20

    p.save()
    buffer.seek(0)
    return send_file(buffer, download_name=f"Pedidos_Keeve_{datetime.now().strftime('%Y%m%d')}.pdf", as_attachment=True)


# ---------- ADMIN SUGERENCIAS ----------
@app.route('/admin/sugerencias')
@admin_required
def admin_sugerencias():
    sugerencias = Sugerencia.query.order_by(Sugerencia.fecha.desc()).all()
    return render_template('admin/sugerencias.html', sugerencias=sugerencias)


# ---------- ADMIN USUARIOS ----------
@app.route('/admin/usuarios')
@admin_required
def admin_usuarios():
    usuarios = Usuario.query.order_by(Usuario.creado.desc()).all()
    return render_template('admin/usuarios.html', usuarios=usuarios)


@app.route('/admin/usuarios/<int:id>/reset-password', methods=['POST'])
@admin_required
def reset_password_usuario(id):
    u = Usuario.query.get_or_404(id)
    nueva_pass = request.form.get('nueva_pass', '').strip()

    if len(nueva_pass) < 4:
        flash('La nueva contraseña debe tener al menos 4 caracteres.', 'error')
        return redirect(url_for('admin_usuarios'))

    u.password_hash = generate_password_hash(nueva_pass)
    db.session.commit()
    flash(f'Contraseña restablecida para el usuario "{u.username}".', 'ok')
    return redirect(url_for('admin_usuarios'))


# ---------- INIT ----------
with app.app_context():
    db.create_all()

if __name__ == '__main__':
    puerto = 5000
    if os.environ.get('WERKZEUG_RUN_MAIN') == 'true' or not app.debug:
        mostrar_acceso_movil(puerto)
        generar_qr_archivo(puerto)
    app.run(host='0.0.0.0', port=puerto, debug=True)