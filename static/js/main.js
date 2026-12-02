document.addEventListener('DOMContentLoaded', () => {
  // --- CONFIGURACIÓN ---
  const NUMERO_WHATSAPP = "521234567890";

  let carrito = JSON.parse(localStorage.getItem('carritoKeeve')) || [];

  // Elementos del DOM
  const overlay = document.getElementById('overlay-carrito');
  const carritoLateral = document.getElementById('carrito-lateral');
  const btnCerrar = document.getElementById('btn-cerrar-carrito');
  const btnAbrir = document.getElementById('btn-abrir-carrito');
  const contador = document.getElementById('contador-carrito');
  const itemsContainer = document.getElementById('carrito-items');
  const totalPrecio = document.getElementById('carrito-total');
  const btnComprar = document.getElementById('btn-comprar');

  // Elementos del Modal de Pago
  const modalPago = document.getElementById('modal-pago');
  const overlayPago = document.getElementById('overlay-pago');
  const btnCerrarPago = document.getElementById('btn-cerrar-pago');
  const formCheckout = document.getElementById('form-checkout');

  function abrirCarrito() {
    if (carritoLateral) carritoLateral.classList.add('abierto');
    if (overlay) overlay.classList.add('activo');
    document.body.classList.add('carrito-abierto');
  }
  function cerrarCarrito() {
    if (carritoLateral) carritoLateral.classList.remove('abierto');
    if (overlay) overlay.classList.remove('activo');
    document.body.classList.remove('carrito-abierto');
  }

  function abrirModalPago() {
    if (modalPago) modalPago.style.display = 'block';
    if (overlayPago) overlayPago.classList.add('activo');
  }

  function cerrarModalPago() {
    if (modalPago) modalPago.style.display = 'none';
    if (overlayPago) overlayPago.classList.remove('activo');
  }

  if (btnAbrir) btnAbrir.addEventListener('click', abrirCarrito);
  if (btnCerrar) btnCerrar.addEventListener('click', cerrarCarrito);
  if (overlay) overlay.addEventListener('click', cerrarCarrito);
  if (btnCerrarPago) btnCerrarPago.addEventListener('click', cerrarModalPago);
  if (overlayPago) overlayPago.addEventListener('click', cerrarModalPago);

  function guardarCarrito() {
    localStorage.setItem('carritoKeeve', JSON.stringify(carrito));
    actualizarUI();
  }

  function actualizarUI() {
    const totalItems = carrito.reduce((sum, item) => sum + item.cantidad, 0);
    if (contador) {
      contador.textContent = totalItems;
      contador.style.display = totalItems > 0 ? 'flex' : 'none';
    }

    if (!itemsContainer || !totalPrecio) return;

    if (carrito.length === 0) {
      itemsContainer.innerHTML = '<p class="carrito-vacio">Tu carrito está vacío. ¡Agrega algo rico!</p>';
      totalPrecio.textContent = '$0.00';
      return;
    }

    itemsContainer.innerHTML = '';
    let total = 0;

    carrito.forEach(item => {
      total += item.precio * item.cantidad;
      const div = document.createElement('div');
      div.classList.add('item-carrito');
      div.innerHTML = `
        ${item.imagen ? `<img src="${item.imagen}" alt="${item.nombre}">` : '<div style="width:70px;height:70px;background:#eee;border-radius:8px;"></div>'}
        <div class="item-info">
          <h4>${item.nombre}</h4>
          <div class="item-precio">$${item.precio.toFixed(2)}</div>
          <div class="item-controles">
            <button onclick="cambiarCantidad(${item.id}, -1)">-</button>
            <span>${item.cantidad}</span>
            <button onclick="cambiarCantidad(${item.id}, 1)">+</button>
          </div>
          <button class="btn-eliminar" onclick="eliminarItem(${item.id})">Eliminar</button>
        </div>
      `;
      itemsContainer.appendChild(div);
    });

    totalPrecio.textContent = `$${total.toFixed(2)}`;
  }

  document.querySelectorAll('.btn-agregar').forEach(btn => {
    btn.addEventListener('click', (e) => {
      const target = e.currentTarget;
      const id = parseInt(target.dataset.id);
      const nombre = target.dataset.nombre;
      const precio = parseFloat(target.dataset.precio);
      const imagen = target.dataset.imagen;

      const itemExistente = carrito.find(item => item.id === id);
      if (itemExistente) {
        itemExistente.cantidad++;
      } else {
        carrito.push({ id, nombre, precio, imagen, cantidad: 1 });
      }

      guardarCarrito();
      abrirCarrito();
    });
  });

  window.cambiarCantidad = (id, cambio) => {
    const item = carrito.find(i => i.id === id);
    if (item) {
      item.cantidad += cambio;
      if (item.cantidad <= 0) {
        carrito = carrito.filter(i => i.id !== id);
      }
      guardarCarrito();
    }
  };

  window.eliminarItem = (id) => {
    carrito = carrito.filter(i => i.id !== id);
    guardarCarrito();
  };

  if (btnComprar) {
    btnComprar.addEventListener('click', () => {
      if (carrito.length === 0) {
        alert("Tu carrito está vacío.");
        return;
      }
      abrirModalPago();
    });
  }

  function obtenerDatosEnvio() {
    const nombre = document.getElementById('pago-nombre')?.value.trim() || '';
    const email = document.getElementById('pago-email')?.value.trim() || '';
    const telefono = document.getElementById('pago-telefono')?.value.trim() || '';
    const direccion = document.getElementById('pago-direccion')?.value.trim() || '';

    if (!nombre || !email || !telefono || !direccion) {
      alert("Por favor completa nombre completo, correo electrónico, número de teléfono y dirección.");
      return null;
    }
    return { nombre, email, telefono, direccion };
  }

  // --- INTEGRACIÓN REAL CON PAYPAL ---
  const paypalContainer = document.getElementById('paypal-button-container');
  const btnPagarPaypalFallback = document.getElementById('btn-pagar-paypal');

  if (window.paypal && paypalContainer) {
    if (btnPagarPaypalFallback) btnPagarPaypalFallback.style.display = 'none';

    window.paypal.Buttons({
      onClick(data, actions) {
        if (carrito.length === 0) {
          alert("Tu carrito está vacío.");
          return actions.reject();
        }
        if (!obtenerDatosEnvio()) {
          return actions.reject();
        }
        return actions.resolve();
      },
      async createOrder() {
        const res = await fetch('/api/paypal/create-order', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ carrito })
        });
        const order = await res.json();
        if (!res.ok || !order.id) {
          alert(order.error || "No se pudo iniciar la orden de PayPal.");
          throw new Error(order.error || "Error creando orden PayPal");
        }
        return order.id;
      },
      async onApprove(data) {
        const clienteInfo = obtenerDatosEnvio();
        const fuentePago = data.paymentSource === 'card' ? 'PayPal - Tarjeta' : 'PayPal';

        const res = await fetch('/api/paypal/capture-order', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            orderID: data.orderID,
            carrito,
            cliente_info: clienteInfo,
            metodo_etiqueta: fuentePago
          })
        });
        const result = await res.json();
        if (res.ok && result.status === 'COMPLETED') {
          const msgFactura = result.factura_enviada
            ? 'El comprobante de compra fue enviado correctamente.'
            : 'Pedido guardado (revisa FORMSPREE_FACTURA_URL en .env para el comprobante).';
          alert(`¡Pago aprobado con éxito! Pedido #${result.pedido_id} registrado. ${msgFactura}`);
          carrito = [];
          guardarCarrito();
          cerrarModalPago();
          cerrarCarrito();
          if (formCheckout) formCheckout.reset();
        } else {
          alert(result.error || "No se pudo completar el pago con PayPal.");
        }
      },
      onError(err) {
        console.error('Error en PayPal:', err);
        alert("Ocurrió un error al procesar el pago con PayPal.");
      }
    }).render('#paypal-button-container');
  } else if (btnPagarPaypalFallback) {
    btnPagarPaypalFallback.addEventListener('click', () => {
      alert("Configura PAYPAL_CLIENT_ID y PAYPAL_CLIENT_SECRET en tu archivo .env para activar PayPal.");
    });
  }

  // --- INTEGRACIÓN REAL CON MERCADO PAGO ---
  const btnPagarMp = document.getElementById('btn-pagar-mp');
  if (btnPagarMp) {
    btnPagarMp.addEventListener('click', async () => {
      if (carrito.length === 0) {
        alert("Tu carrito está vacío.");
        return;
      }
      const clienteInfo = obtenerDatosEnvio();
      if (!clienteInfo) return;

      btnPagarMp.disabled = true;
      const textoOriginal = btnPagarMp.textContent;
      btnPagarMp.textContent = "Redirigiendo a Mercado Pago...";

      try {
        const res = await fetch('/api/mercadopago/crear-preferencia', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            carrito,
            cliente_info: clienteInfo
          })
        });
        const pref = await res.json();
        const checkoutUrl = pref.init_point || pref.sandbox_init_point;

        if (res.ok && checkoutUrl) {
          carrito = [];
          guardarCarrito();
          window.location.href = checkoutUrl;
        } else {
          alert(pref.error || "No se pudo generar el enlace de Mercado Pago. Revisa tu MP_ACCESS_TOKEN.");
          btnPagarMp.disabled = false;
          btnPagarMp.textContent = textoOriginal;
        }
      } catch (err) {
        console.error('Error en Mercado Pago:', err);
        alert("Error de conexión al intentar abrir Mercado Pago.");
        btnPagarMp.disabled = false;
        btnPagarMp.textContent = textoOriginal;
      }
    });
  }

  // --- ENVÍO DE SUGERENCIAS A BASE DE DATOS + FORMSPREE ---
  const formSugerenciasCorreo = document.getElementById('form-sugerencias-correo');
  if (formSugerenciasCorreo) {
    formSugerenciasCorreo.addEventListener('submit', async (e) => {
      e.preventDefault();

      const email = document.getElementById('sug-email')?.value.trim() || '';
      const asunto = document.getElementById('sug-asunto')?.value.trim() || '';
      const mensaje = document.getElementById('sug-mensaje')?.value.trim() || '';

      try {
        await fetch('/api/guardar_sugerencia', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            email,
            asunto_producto: asunto,
            mensaje
          })
        });
      } catch (err) {
        console.warn('No se pudo guardar en BD:', err);
      }

      const formspreeEndpoint = formSugerenciasCorreo.getAttribute('action')?.trim();
      if (!formspreeEndpoint) {
        alert('¡Gracias! Tu comentario quedó guardado en nuestro buzón.');
        formSugerenciasCorreo.reset();
        return;
      }

      try {
        const res = await fetch(formspreeEndpoint, {
          method: 'POST',
          headers: {
            'Accept': 'application/json',
            'Content-Type': 'application/json'
          },
          body: JSON.stringify({
            _subject: `Sugerencia Këvee Akka · ${asunto}`,
            email,
            asunto_producto: asunto,
            mensaje
          })
        });

        if (res.ok) {
          alert('¡Gracias! Tu sugerencia o comentario fue enviado con éxito.');
          formSugerenciasCorreo.reset();
        } else {
          alert('Se guardó en el buzón interno, pero revisa la URL de Formspree.');
        }
      } catch (err) {
        alert('Se guardó en el buzón interno, pero hubo un error de red con Formspree.');
      }
    });
  }

  if (formCheckout) {
    formCheckout.addEventListener('submit', (e) => {
      e.preventDefault();
    });
  }

  actualizarUI();
});