# -*- coding: utf-8 -*-
import tkinter as tk
from tkinter import ttk, messagebox
import serial, mysql.connector, datetime, time
from serial.tools import list_ports

# ---------- CONFIG ----------
COM_PORT = 'COM3'
BAUDRATE = 9600

DB_HOST = 'localhost'
DB_USER = 'root'
DB_PASS = '1234'
DB_NAME = 'gimnasio'
# ----------------------------

PLANES = {
    'Mensual ($300)':     {'months': 1,  'price': 300,  'internal': 'mensual'},
    'Trimestral ($1200)': {'months': 3,  'price': 1200, 'internal': 'trimestral'},
    'Anual ($4200)':      {'months': 12, 'price': 4200, 'internal': 'anual'},
}

# ---------- DB HELPERS ----------
def db_connect():
    return mysql.connector.connect(
        host=DB_HOST, user=DB_USER, password=DB_PASS, database=DB_NAME
    )

def get_member_by_uid(uid):
    conn = db_connect(); cur = conn.cursor(dictionary=True)
    cur.execute("""
        SELECT m.*, c.card_uid
        FROM cards c JOIN members m ON m.member_id = c.member_id
        WHERE c.card_uid = %s
    """, (uid,))
    row = cur.fetchone(); cur.close(); conn.close()
    return row

def get_all_members(filter_text=""):
    conn = db_connect(); cur = conn.cursor(dictionary=True)
    if filter_text:
        like = f"%{filter_text}%"
        cur.execute("""
            SELECT m.member_id, c.card_uid, m.first_name, m.last_name, m.email, m.phone,
                   m.gender, m.plan_name, m.plan_price, m.end_date, m.status
            FROM members m
            JOIN cards c ON c.member_id = m.member_id
            WHERE m.first_name LIKE %s OR m.last_name LIKE %s OR m.email LIKE %s
               OR m.phone LIKE %s OR c.card_uid LIKE %s
            ORDER BY m.member_id DESC
        """, (like, like, like, like, like))
    else:
        cur.execute("""
            SELECT m.member_id, c.card_uid, m.first_name, m.last_name, m.email, m.phone,
                   m.gender, m.plan_name, m.plan_price, m.end_date, m.status
            FROM members m
            JOIN cards c ON c.member_id = m.member_id
            ORDER BY m.member_id DESC
        """)
    rows = cur.fetchall(); cur.close(); conn.close()
    return rows

def insert_log(uid, result, note=None):
    conn = db_connect(); cur = conn.cursor()
    cur.execute("INSERT INTO access_log(card_uid, result, note) VALUES(%s,%s,%s)", (uid, result, note))
    conn.commit(); cur.close(); conn.close()

def register_member(data):
    pm = PLANES[data['plan_key']]
    conn = db_connect(); cur = conn.cursor()
    cur.execute("""
      INSERT INTO members(first_name,last_name,email,phone,gender,plan_name,plan_price,start_date,end_date,status)
      VALUES(%s,%s,%s,%s,%s,%s,%s,NOW(), DATE_ADD(NOW(), INTERVAL %s MONTH), 'active')
    """, (data['first_name'], data['last_name'], data['email'], data['phone'], data['gender'],
          pm['internal'], pm['price'], pm['months']))
    member_id = cur.lastrowid
    cur.execute("INSERT INTO cards(card_uid, member_id) VALUES(%s,%s)", (data['uid'], member_id))
    conn.commit(); cur.close(); conn.close()

def update_member(member_id, data):
    pm = PLANES[data['plan_key']]
    conn = db_connect(); cur = conn.cursor()
    cur.execute("""
        UPDATE members SET
          first_name=%s, last_name=%s, email=%s, phone=%s, gender=%s,
          plan_name=%s, plan_price=%s
        WHERE member_id=%s
    """, (data['first_name'], data['last_name'], data['email'], data['phone'], data['gender'],
          pm['internal'], pm['price'], member_id))
    conn.commit(); cur.close(); conn.close()

def delete_member(uid):
    conn = db_connect(); cur = conn.cursor()
    cur.execute("SELECT member_id FROM cards WHERE card_uid=%s", (uid,))
    row = cur.fetchone()
    cur.execute("DELETE FROM cards WHERE card_uid=%s", (uid,))
    if row: cur.execute("DELETE FROM members WHERE member_id=%s", (row[0],))
    conn.commit(); cur.close(); conn.close()

def admin_auth(username, password):
    conn = db_connect(); cur = conn.cursor()
    cur.execute("SELECT 1 FROM admins WHERE username=%s AND password=%s", (username, password))
    ok = cur.fetchone() is not None
    cur.close(); conn.close()
    return ok


# ---------- APP ----------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Control de Acceso - Gimnasio")
        self.geometry("1000x640")
        self.resizable(False, False)

        # Evitar AttributeError si se llaman métodos antes de crear widgets:
        self.ent_nombre_a = self.ent_apellido_a = self.ent_correo_a = self.ent_tel_a = None
        self.cb_gen_a = self.cb_plan_a = None
        self.btn_habilitar = self.btn_guardar = self.btn_eliminar = None
        self.var_uid_a = self.var_nombre_a = self.var_apellido_a = self.var_correo_a = self.var_tel_a = self.var_genero_a = self.var_plan_a = None

        style = ttk.Style()
        try: style.theme_use('clam')
        except: pass

        # Serial
        self.ser = self._open_serial()
        if self.ser:
            time.sleep(1.0)
            try: self.ser.reset_input_buffer()
            except: pass

        # Estado
        self.mode = 'home'
        self.accept_reads = False
        self.last_uid = ""
        self.last_ts  = 0
        self.is_admin = False
        self.admin_name = ""

        
        top = ttk.Frame(self, padding=14); top.pack(fill='x')
        ttk.Label(top, text="Control de Acceso - Gimnasio", font=("Segoe UI", 18, "bold")).pack(side='left')
        self.lbl_hora = ttk.Label(top, text="", font=("Segoe UI", 12)); self.lbl_hora.pack(side='right')

        self.lbl_estado = ttk.Label(self, text="Seleccione una opción para comenzar.", font=("Segoe UI", 12))
        self.lbl_estado.pack(anchor='w', padx=16)

        # Contenedor
        self.body = ttk.Frame(self, padding=12); self.body.pack(fill='both', expand=True)

        # Vistas
        self._build_home()
        self._build_login_view()
        self._build_register_view()
        self._build_admin_view()

        self.show('home')
        self.tick_clock()
        self.poll_serial()

    # ---------- HOME ----------
    def _build_home(self):
        self.frm_home = ttk.Frame(self.body, padding=20)
        ttk.Label(self.frm_home, text="¿Qué deseas hacer?", font=("Segoe UI", 16, "bold")).pack(pady=10)
        b = ttk.Frame(self.frm_home); b.pack(pady=10)
        ttk.Button(b, text="Iniciar sesión", command=lambda: self.set_mode('login')).grid(row=0, column=0, padx=10)
        ttk.Button(b, text="Registrarme",   command=lambda: self.set_mode('register')).grid(row=0, column=1, padx=10)
        ttk.Button(b, text="Admin",         command=self.open_admin_login).grid(row=0, column=2, padx=10)
        ttk.Label(self.frm_home, text="Acerque una tarjeta al lector cuando elija un modo.\nCierre el Monitor Serie del IDE antes de usar esta app.").pack(pady=12)

    # ---------- LOGIN ----------
    def _build_login_view(self):
        self.frm_login = ttk.Labelframe(self.body, text="Iniciar sesión (lector RFID)", padding=16)
        f = self.frm_login
        ttk.Label(f, text="UID:").grid(row=0, column=0, sticky='w'); self.lbl_uid = ttk.Label(f, text="-"); self.lbl_uid.grid(row=0, column=1, sticky='w')
        ttk.Label(f, text="Nombre:").grid(row=1, column=0, sticky='w'); self.lbl_nombre = ttk.Label(f, text="-"); self.lbl_nombre.grid(row=1, column=1, sticky='w')
        ttk.Label(f, text="Plan / Vence:").grid(row=2, column=0, sticky='w'); self.lbl_plan = ttk.Label(f, text="-"); self.lbl_plan.grid(row=2, column=1, sticky='w')
        ttk.Button(f, text="Volver", command=lambda: self.set_mode('home')).grid(row=3, column=1, pady=8, sticky='e')

    # ---------- REGISTRO ----------
    def _build_register_view(self):
        self.frm_reg = ttk.Labelframe(self.body, text="Registro (solo altas nuevas)", padding=16)
        fr = self.frm_reg
        self.var_uid = tk.StringVar(value="Esperando lectura de tarjeta...")
        ttk.Label(fr, text="UID:").grid(row=0, column=0, sticky='w'); ttk.Label(fr, textvariable=self.var_uid).grid(row=0, column=1, sticky='w')

        self.var_nombre = tk.StringVar(); self.ent_nombre = ttk.Entry(fr, textvariable=self.var_nombre, width=30, state='disabled')
        self.var_apellido = tk.StringVar(); self.ent_apellido = ttk.Entry(fr, textvariable=self.var_apellido, width=30, state='disabled')
        self.var_correo = tk.StringVar(); self.ent_correo = ttk.Entry(fr, textvariable=self.var_correo, width=30, state='disabled')
        self.var_tel = tk.StringVar(); self.ent_tel = ttk.Entry(fr, textvariable=self.var_tel, width=20, state='disabled')
        self.var_genero = tk.StringVar(value='M'); self.cb_gen = ttk.Combobox(fr, textvariable=self.var_genero, values=['M','F','Otro'], width=10, state='disabled')
        self.var_plan = tk.StringVar(value=list(PLANES.keys())[0]); self.cb_plan = ttk.Combobox(fr, textvariable=self.var_plan, values=list(PLANES.keys()), width=20, state='disabled')

        ttk.Label(fr, text="Nombre:").grid(row=1, column=0, sticky='w'); self.ent_nombre.grid(row=1, column=1)
        ttk.Label(fr, text="Apellido:").grid(row=1, column=2, sticky='w'); self.ent_apellido.grid(row=1, column=3)
        ttk.Label(fr, text="Correo:").grid(row=2, column=0, sticky='w'); self.ent_correo.grid(row=2, column=1)
        ttk.Label(fr, text="Teléfono:").grid(row=2, column=2, sticky='w'); self.ent_tel.grid(row=2, column=3)
        ttk.Label(fr, text="Género:").grid(row=3, column=0, sticky='w'); self.cb_gen.grid(row=3, column=1)
        ttk.Label(fr, text="Paquete:").grid(row=3, column=2, sticky='w'); self.cb_plan.grid(row=3, column=3)

        self.btn_registrar = ttk.Button(fr, text="Registrar", command=self.on_registrar, state='disabled')
        self.btn_registrar.grid(row=4, column=0, pady=12)
        ttk.Button(fr, text="Cancelar", command=lambda: self.set_mode('home')).grid(row=4, column=3, pady=12)

    # ---------- ADMIN ----------
    def _build_admin_view(self):
        self.frm_admin = ttk.Labelframe(self.body, text="Administrador (listar, buscar, ver, editar, eliminar)", padding=16)
        fa = self.frm_admin
        self.lbl_admin_user = ttk.Label(fa, text="Admin: -", font=("Segoe UI", 10, "bold"))
        self.lbl_admin_user.grid(row=0, column=0, sticky='w')
        ttk.Button(fa, text="Cerrar sesión", command=self.admin_logout).grid(row=0, column=3, sticky='e')

        # BUSCAR
        srow = ttk.Frame(fa); srow.grid(row=1, column=0, columnspan=4, sticky='ew', pady=(4,8))
        ttk.Label(srow, text="Buscar:").pack(side='left')
        self.var_search = tk.StringVar()
        ttk.Entry(srow, textvariable=self.var_search, width=40).pack(side='left', padx=6)
        ttk.Button(srow, text="Buscar", command=self.admin_reload_table).pack(side='left')
        ttk.Button(srow, text="Limpiar", command=self.admin_clear_search).pack(side='left', padx=4)

        # TABLA
        cols = ("member_id","card_uid","first_name","last_name","email","phone","gender","plan_name","plan_price","end_date","status")
        self.tree = ttk.Treeview(fa, columns=cols, show="headings", height=10)
        headers = {
            "member_id":"ID","card_uid":"UID","first_name":"Nombre","last_name":"Apellido",
            "email":"Correo","phone":"Teléfono","gender":"Género","plan_name":"Plan",
            "plan_price":"Precio","end_date":"Vence","status":"Estado"
        }
        for c in cols:
            self.tree.heading(c, text=headers[c])
            self.tree.column(c, width=110 if c in ("email","card_uid") else 95, anchor='w')
        self.tree.grid(row=2, column=0, columnspan=4, sticky='nsew')
        vsb = ttk.Scrollbar(fa, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        vsb.grid(row=2, column=4, sticky='ns', padx=(4,0))
        self.tree.bind("<<TreeviewSelect>>", self.on_table_select)
        self.tree.bind("<MouseWheel>", lambda e: self.tree.yview_scroll(int(-1*(e.delta/120)), "units"))
        self.admin_reload_table()

        # DETALLE
        df = ttk.Labelframe(fa, text="Detalle del usuario", padding=10)
        df.grid(row=3, column=0, columnspan=4, sticky='ew', pady=10)
        self.var_uid_a = tk.StringVar(value="-")
        ttk.Label(df, text="UID:").grid(row=0, column=0, sticky='w')
        ttk.Label(df, textvariable=self.var_uid_a).grid(row=0, column=1, sticky='w')

        self.var_nombre_a = tk.StringVar(); self.ent_nombre_a = ttk.Entry(df, textvariable=self.var_nombre_a, width=30, state='disabled')
        self.var_apellido_a = tk.StringVar(); self.ent_apellido_a = ttk.Entry(df, textvariable=self.var_apellido_a, width=30, state='disabled')
        self.var_correo_a = tk.StringVar(); self.ent_correo_a = ttk.Entry(df, textvariable=self.var_correo_a, width=30, state='disabled')
        self.var_tel_a = tk.StringVar(); self.ent_tel_a = ttk.Entry(df, textvariable=self.var_tel_a, width=20, state='disabled')
        self.var_genero_a = tk.StringVar(value='M'); self.cb_gen_a = ttk.Combobox(df, textvariable=self.var_genero_a, values=['M','F','Otro'], width=10, state='disabled')
        self.var_plan_a = tk.StringVar(value=list(PLANES.keys())[0]); self.cb_plan_a = ttk.Combobox(df, textvariable=self.var_plan_a, values=list(PLANES.keys()), width=20, state='disabled')

        ttk.Label(df, text="Nombre:").grid(row=1, column=0, sticky='w'); self.ent_nombre_a.grid(row=1, column=1)
        ttk.Label(df, text="Apellido:").grid(row=1, column=2, sticky='w'); self.ent_apellido_a.grid(row=1, column=3)
        ttk.Label(df, text="Correo:").grid(row=2, column=0, sticky='w'); self.ent_correo_a.grid(row=2, column=1)
        ttk.Label(df, text="Teléfono:").grid(row=2, column=2, sticky='w'); self.ent_tel_a.grid(row=2, column=3)
        ttk.Label(df, text="Género:").grid(row=3, column=0, sticky='w'); self.cb_gen_a.grid(row=3, column=1)
        ttk.Label(df, text="Paquete:").grid(row=3, column=2, sticky='w'); self.cb_plan_a.grid(row=3, column=3)

        # BOTONES
        btns = ttk.Frame(df); btns.grid(row=4, column=0, columnspan=4, sticky='e', pady=8)
        self.btn_habilitar = ttk.Button(btns, text="Habilitar edición", command=self.admin_enable_edit, state='disabled')
        self.btn_guardar = ttk.Button(btns, text="Guardar", command=self.admin_save, state='disabled')
        self.btn_eliminar = ttk.Button(btns, text="Eliminar", command=self.admin_delete, state='disabled')
        self.btn_habilitar.grid(row=0, column=0, padx=6)
        self.btn_guardar.grid(row=0, column=1, padx=6)
        self.btn_eliminar.grid(row=0, column=2, padx=6)

        fa.rowconfigure(2, weight=1)
        fa.columnconfigure(1, weight=1)

    # ---------- ADMIN: LOGIN/LOGOUT ----------
    def open_admin_login(self):
        win = tk.Toplevel(self)
        win.title("Login admin"); win.resizable(False, False)
        ttk.Label(win, text="Usuario:").grid(row=0, column=0, padx=8, pady=6, sticky='e')
        ttk.Label(win, text="Contraseña:").grid(row=1, column=0, padx=8, pady=6, sticky='e')
        u = tk.StringVar(); p = tk.StringVar()
        ent_u = ttk.Entry(win, textvariable=u, width=24); ent_u.grid(row=0, column=1, padx=8, pady=6)
        ent_p = ttk.Entry(win, textvariable=p, width=24, show="*"); ent_p.grid(row=1, column=1, padx=8, pady=6)
        ent_u.focus_set()
        def do_login():
            if admin_auth(u.get().strip(), p.get().strip()):
                self.is_admin = True; self.admin_name = u.get().strip()
                self.lbl_admin_user.config(text=f"Admin: {self.admin_name}")
                win.destroy()
                self.set_mode('admin')
            else:
                messagebox.showerror("Admin", "Credenciales inválidas")
        ttk.Button(win, text="Entrar", command=do_login).grid(row=2, column=0, columnspan=2, pady=8)
        win.bind('<Return>', lambda e: do_login())

    def admin_logout(self):
        self.is_admin = False; self.admin_name = ""
        self.lbl_admin_user.config(text="Admin: -")
        self.set_mode('home')

    # ---------- ADMIN: TABLA Y DETALLE ----------
    def admin_reload_table(self):
        for i in self.tree.get_children():
            self.tree.delete(i)
        rows = get_all_members(self.var_search.get().strip())
        for r in rows:
            end_s = r['end_date'].strftime("%Y-%m-%d %H:%M:%S") if r['end_date'] else ""
            self.tree.insert("", "end", values=(
                r['member_id'], r['card_uid'], r['first_name'], r['last_name'],
                r['email'], r['phone'], r['gender'], r['plan_name'],
                f"{r['plan_price']:.2f}", end_s, r['status']
            ))
        self.admin_clear_detail(disable_only=True)

    def admin_clear_search(self):
        self.var_search.set("")
        self.admin_reload_table()

    def on_table_select(self, event):
        sel = self.tree.selection()
        if not sel:
            self.admin_clear_detail(disable_only=True); return
        vals = self.tree.item(sel[0], 'values')
        self.admin_current_member_id = int(vals[0])
        self.admin_current_uid = vals[1]
        if self.var_uid_a:      self.var_uid_a.set(vals[1])
        if self.var_nombre_a:   self.var_nombre_a.set(vals[2])
        if self.var_apellido_a: self.var_apellido_a.set(vals[3])
        if self.var_correo_a:   self.var_correo_a.set(vals[4])
        if self.var_tel_a:      self.var_tel_a.set(vals[5])
        if self.var_genero_a:   self.var_genero_a.set(vals[6])
        if self.var_plan_a:
            internal = vals[7]
            for label, meta in PLANES.items():
                if meta['internal'] == internal:
                    self.var_plan_a.set(label); break
        for name in ("ent_nombre_a","ent_apellido_a","ent_correo_a","ent_tel_a","cb_gen_a","cb_plan_a"):
            w = getattr(self, name, None)
            if w: w.config(state='disabled')
        if self.btn_habilitar: self.btn_habilitar.config(state='normal')
        if self.btn_eliminar:  self.btn_eliminar.config(state='normal')
        if self.btn_guardar:   self.btn_guardar.config(state='disabled')

    def admin_clear_detail(self, disable_only=False):
        for name in ("ent_nombre_a","ent_apellido_a","ent_correo_a","ent_tel_a","cb_gen_a","cb_plan_a"):
            w = getattr(self, name, None)
            if w: w.config(state='disabled')
        for name in ("btn_habilitar","btn_guardar","btn_eliminar"):
            b = getattr(self, name, None)
            if b: b.config(state='disabled')
        if not disable_only:
            self.admin_current_member_id = None
            self.admin_current_uid = None
            if self.var_uid_a:      self.var_uid_a.set("-")
            if self.var_nombre_a:   self.var_nombre_a.set("")
            if self.var_apellido_a: self.var_apellido_a.set("")
            if self.var_correo_a:   self.var_correo_a.set("")
            if self.var_tel_a:      self.var_tel_a.set("")
            if self.var_genero_a:   self.var_genero_a.set("M")
            if self.var_plan_a:     self.var_plan_a.set(list(PLANES.keys())[0])

    def admin_enable_edit(self):
        if not hasattr(self, "admin_current_member_id") or self.admin_current_member_id is None:
            return
        for name in ("ent_nombre_a","ent_apellido_a","ent_correo_a","ent_tel_a","cb_gen_a","cb_plan_a"):
            w = getattr(self, name, None)
            if w: w.config(state='normal')
        if self.btn_guardar: self.btn_guardar.config(state='normal')

    def admin_save(self):
        if not hasattr(self, "admin_current_member_id") or self.admin_current_member_id is None:
            return
        payload = {
            'first_name': self.var_nombre_a.get().strip(),
            'last_name':  self.var_apellido_a.get().strip(),
            'email':      self.var_correo_a.get().strip(),
            'phone':      self.var_tel_a.get().strip(),
            'gender':     self.var_genero_a.get().strip(),
            'plan_key':   self.var_plan_a.get().strip(),
        }
        update_member(self.admin_current_member_id, payload)
        messagebox.showinfo("Admin", "Cambios guardados.")
        self.admin_reload_table()

    def admin_delete(self):
        if not hasattr(self, "admin_current_uid") or not self.admin_current_uid:
            return
        if messagebox.askyesno("Eliminar", "¿Eliminar este usuario y desvincular la tarjeta?"):
            delete_member(self.admin_current_uid)
            messagebox.showinfo("Admin", "Usuario eliminado.")
            self.admin_reload_table()

    # ---------- REGISTRO ----------
    def on_registrar(self):
        uid = self.var_uid.get().strip()
        if not uid or uid.startswith("Esperando"):
            messagebox.showwarning("Registro", "Primero acerque una tarjeta nueva.")
            return
        if get_member_by_uid(uid):
            messagebox.showinfo("Registro", "Esa tarjeta ya está registrada. Use Admin para editar/eliminar.")
            return
        data = {
            'uid': uid,
            'first_name': self.var_nombre.get().strip(),
            'last_name':  self.var_apellido.get().strip(),
            'email':      self.var_correo.get().strip(),
            'phone':      self.var_tel.get().strip(),
            'gender':     self.var_genero.get().strip(),
            'plan_key':   self.var_plan.get().strip(),
        }
        for k in ['first_name','last_name','email','phone']:
            if not data[k]:
                messagebox.showwarning("Registro", f"Campo obligatorio: {k}")
                return
        register_member(data)
        messagebox.showinfo("Registro", "Usuario registrado correctamente.")
        self.set_mode('home')

    # ---------- LECTURA UID ----------
    def procesar_uid(self, uid):
        if not self.accept_reads:
            return
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if self.mode == 'login':
            self.lbl_uid.config(text=uid)
            m = get_member_by_uid(uid)
            if not m:
                self.lbl_nombre.config(text="-"); self.lbl_plan.config(text="-")
                self.lbl_estado.config(text="Usuario no registrado. Use REGISTRO.")
                insert_log(uid, 'UNREGISTERED', 'Sin registro')
                return
            end_dt = m['end_date']
            if isinstance(end_dt, str):
                try: end_dt = datetime.datetime.fromisoformat(end_dt)
                except: pass
            vigente = True
            try: vigente = (end_dt >= datetime.datetime.now())
            except: pass
            nombre = f"{m['first_name']} {m['last_name']}"
            self.lbl_nombre.config(text=nombre)
            self.lbl_plan.config(text=f"{m['plan_name'].upper()} | Vence: {m['end_date']}")
            if vigente and m['status']=='active':
                self.lbl_estado.config(text=f"BIENVENIDO, {nombre}. Hora: {now}")
                insert_log(uid, 'ALLOW', 'Acceso permitido')
            else:
                self.lbl_estado.config(text=f"PLAN VENCIDO/INACTIVO. {nombre}. Hora: {now}")
                insert_log(uid, 'EXPIRED', 'Plan vencido o inactivo')
            return

        if self.mode == 'register':
            self.var_uid.set(uid)
            m = get_member_by_uid(uid)
            if m:
                self.lbl_estado.config(text="Tarjeta ya registrada. Contacte al ADMIN para editar/eliminar.")
                return
            for e in [self.ent_nombre,self.ent_apellido,self.ent_correo,self.ent_tel,self.cb_gen,self.cb_plan]:
                e.config(state='normal')
            self.btn_registrar.config(state='normal')
            self.lbl_estado.config(text="UID capturado. Llene los campos y presione Registrar.")
            return

    # ---------- SERIAL ----------
    def _open_serial(self):
        candidatos = []
        for p in list_ports.comports():
            desc = (p.description or "").lower()
            if any(k in desc for k in ["arduino","ch340","cp210","usb serial"]):
                candidatos.append(p.device)
        puertos = candidatos or [COM_PORT]
        for dev in puertos:
            try:
                return serial.Serial(dev, BAUDRATE, timeout=0.3)
            except Exception:
                continue
        messagebox.showwarning("Serial", "No se pudo abrir el puerto serial. Verifique COM y cierre el Monitor Serie.")
        return None

    def poll_serial(self):
        try:
            if self.ser and self.ser.in_waiting:
                line = self.ser.readline().decode(errors='ignore').strip()
                if line:
                    uid = line.replace(" ", "")
                    t = time.time()
                    if self.accept_reads and (uid != self.last_uid or (t - self.last_ts) > 2):
                        self.procesar_uid(uid)
                        self.last_uid, self.last_ts = uid, t
        except Exception:
            pass
        self.after(100, self.poll_serial)

    def tick_clock(self):
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.lbl_hora.config(text=now)
        self.after(1000, self.tick_clock)

    # ---------- NAVEGACIÓN DE VISTAS ----------
    def show(self, key):
        for w in (self.frm_home, self.frm_login, self.frm_reg, self.frm_admin):
            w.pack_forget()
        if key == 'home':    self.frm_home.pack(fill='both', expand=True)
        if key == 'login':   self.frm_login.pack(fill='x', padx=12, pady=6)
        if key == 'register':self.frm_reg.pack(fill='x', padx=12, pady=6)
        if key == 'admin':   self.frm_admin.pack(fill='both', expand=True)

    def set_mode(self, mode):
        self.mode = mode
        self.accept_reads = (mode in ('login','register'))
        if mode == 'home':
            self.lbl_estado.config(text="Seleccione una opción para comenzar.")
            self.last_uid = ""; self.last_ts = 0
        elif mode == 'login':
            self.lbl_estado.config(text="Modo INICIAR SESIÓN. Pase su tarjeta...")
            self.lbl_uid.config(text='-'); self.lbl_nombre.config(text='-'); self.lbl_plan.config(text='-')
        elif mode == 'register':
            self.lbl_estado.config(text="Modo REGISTRO. Pase una tarjeta nueva...")
            self.var_uid.set("Esperando lectura de tarjeta...")
            for e in [self.ent_nombre,self.ent_apellido,self.ent_correo,self.ent_tel,self.cb_gen,self.cb_plan]:
                e.config(state='disabled')
            self.btn_registrar.config(state='disabled')
        elif mode == 'admin':
            self.lbl_estado.config(text="Panel de administración")
            self.admin_reload_table()
        self.show(mode)


# ---------- ARRANQUE ----------
if __name__ == "__main__":
    try:
        app = App()
        app.mainloop()
    except Exception as e:
        import traceback
        print("ERROR al iniciar la app:\n", traceback.format_exc())
        input("Presiona una tecla para cerrar...")
