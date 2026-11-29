import tkinter as tk
from tkinter import ttk, simpledialog, messagebox, filedialog

import threading
import math
import time
from concurrent.futures import ThreadPoolExecutor

import os
import logging
import hashlib
import hmac
import uuid
from pathlib import Path

from automacoes import (
    executar_comando,
    normalizar_texto,
    tirar_print,
    obter_ultimo_print,
)
from automacoes.perfil_publico import executar_comando_publico
from automacoes.intents import ConversationContext, Intent
from automacoes.task_manager import StepStatus, TaskManager, TaskStatus
from automacoes.conversation_store import ConversationStore
from automacoes.memory_store import MemoryStore
from automacoes.memory_intelligence import MemoryIntelligence
from automacoes.indexador import FileIndexer, OverlappingScanError, ScanJobState, ScanProgress

from ia.qwen import (
    perguntar,
    analisar_imagem,
)
from ia.preferencias import PreferenceStore

from ia.tts import falar

from audio.gravacao import gravar_audio, gravar_aula_teams, classificar_comando_aula, gravar_aula_continua
from ia.whisper import transcrever

# ==========================================================
# LOG DO JARVIS
# ==========================================================

PASTA_LOGS = os.path.join(
    os.path.dirname(__file__),
    "logs",
)

os.makedirs(PASTA_LOGS, exist_ok=True)

ARQUIVO_LOG = os.path.join(
    PASTA_LOGS,
    "jarvis.log",
)

logging.basicConfig(
    filename=ARQUIVO_LOG,
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    encoding="utf-8",
)

# ==========================================================
# CONFIGURAÇÃO
# ==========================================================

LARGURA = 1000
ALTURA = 700
HASH_SENHA_PERFIL = "88f964f6d945d6cf01603f3353fb18e597e843df0adb6ee376c0c2dd22dee453"


class JarvisInterface:

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Jarvis")
        self.root.geometry("1200x750")
        self.root.minsize(900, 600)
        self._closing = False
        self._close_deadline = None
        self.root.protocol("WM_DELETE_WINDOW", self.fechar)

        try:
            self.root.state("zoomed")
        except Exception:
            pass

        self.executor = ThreadPoolExecutor(max_workers=4)
        self.tts_lock = threading.Lock()
        self.tarefas_ativas = 0
        self.tarefas_lock = threading.Lock()
        self.gravacao_aula_thread = None
        self.gravacao_aula_stop = None
        self.perfil_atual = "P" + chr(250) + "blico"
        self.contexto_intencoes = ConversationContext()
        self.contexto_intencoes_lock = threading.Lock()
        self.task_manager = TaskManager()
        self.preference_store = PreferenceStore()
        self.memory_store = MemoryStore()
        self.memory_intelligence = MemoryIntelligence()
        self.file_indexer = FileIndexer()
        self._index_job = None
        self._index_jobs = {}
        self._index_progress_lock = threading.Lock()
        self._index_progress_latest = None
        self._index_progress_by_job = {}
        self._index_completion_by_job = {}
        self._index_poll_scheduled = False
        self.pending_memory_action = None
        self.conversation_store = ConversationStore()
        self.persistence_executor = ThreadPoolExecutor(max_workers=1)
        self.conversation_id = None
        self.conversation_messages = []
        self._conversation_message_keys = set()
        self._conversation_message_lock = threading.RLock()

        self.criar_estilo()
        self.criar_interface()
        self.atualizar_conversas_recentes()
        self.atualizar_status("Pronto")

    # ======================================================
    # ESTILO
    # ======================================================

    def criar_estilo(self):
        try:
            ttk.Style().theme_use("clam")
        except Exception:
            pass

    def criar_interface(self):
        sidebar_bg = "#f1f0eb"
        main_bg = "#fbfaf8"
        texto = "#282724"
        suave = "#85837c"
        painel = "#ffffff"

        self.root.configure(bg=main_bg)
        self.root.grid_rowconfigure(0, weight=1)
        self.root.grid_columnconfigure(0, weight=0, minsize=238)
        self.root.grid_columnconfigure(1, weight=1)

        sidebar = tk.Frame(self.root, bg=sidebar_bg, width=238)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)
        sidebar.grid_rowconfigure(4, weight=1)
        sidebar.grid_columnconfigure(0, weight=1)

        marca = tk.Frame(sidebar, bg=sidebar_bg)
        marca.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 17))
        logo = tk.Canvas(marca, width=29, height=29, bg=sidebar_bg, highlightthickness=0)
        logo.pack(side="left", padx=(0, 10))
        self._pilula(logo, 1, 1, 28, 28, 8, "#191918")
        logo.create_text(14, 14, text="N", fill="#ffffff", font=("Segoe UI", 11, "bold"))
        tk.Label(marca, text="Jarvis", font=("Segoe UI", 10, "bold"),
                 fg=texto, bg=sidebar_bg).pack(side="left")

        self.botao_nova_conversa = tk.Canvas(
            sidebar,
            width=218,
            height=40,
            bg=sidebar_bg,
            highlightthickness=0,
            cursor="hand2",
        )
        self.botao_nova_conversa.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 24))
        self._desenhar_botao_nova_conversa()
        self.botao_nova_conversa.bind("<Button-1>", lambda evento: self.nova_conversa())
        self.botao_nova_conversa.bind(
            "<Enter>", lambda evento: self._desenhar_botao_nova_conversa(hover=True)
        )
        self.botao_nova_conversa.bind(
            "<Leave>", lambda evento: self._desenhar_botao_nova_conversa()
        )

        tk.Label(sidebar, text="RECENTES", font=("Segoe UI", 7, "bold"),
                 fg="#99968e", bg=sidebar_bg, anchor="w").grid(
            row=2, column=0, sticky="ew", padx=20, pady=(0, 8)
        )
        self.recentes_frame = tk.Frame(sidebar, bg=sidebar_bg)
        self.recentes_frame.grid(row=3, column=0, sticky="new", padx=10, pady=4)
        self.recentes_vazio = tk.Label(
            self.recentes_frame,
            text="Suas conversas aparecerao aqui.",
            font=("Segoe UI", 8), fg=suave, bg=sidebar_bg,
            anchor="w", wraplength=195, justify="left",
        )

        tk.Frame(sidebar, bg="#dfddd6", height=1).grid(
            row=5, column=0, sticky="ew", padx=10, pady=(0, 0)
        )
        usuario = tk.Frame(sidebar, bg=sidebar_bg)
        usuario.grid(row=6, column=0, sticky="ew", padx=16, pady=14)
        avatar = tk.Canvas(usuario, width=32, height=32, bg=sidebar_bg, highlightthickness=0)
        avatar.pack(side="left", padx=(0, 10))
        avatar.create_oval(1, 1, 31, 31, fill="#dedbd2", outline="")
        avatar.create_text(16, 16, text="M", fill="#68665f", font=("Segoe UI", 8, "bold"))
        dados_usuario = tk.Frame(usuario, bg=sidebar_bg)
        dados_usuario.pack(side="left")
        tk.Label(dados_usuario, text="Mateus", font=("Segoe UI", 8, "bold"),
                 fg=texto, bg=sidebar_bg, anchor="w").pack(anchor="w")
        tk.Label(dados_usuario, text="Jarvis local", font=("Segoe UI", 7),
                 fg=suave, bg=sidebar_bg, anchor="w").pack(anchor="w", pady=(2, 0))

        principal = tk.Frame(self.root, bg=main_bg)
        principal.grid(row=0, column=1, sticky="nsew")
        principal.grid_rowconfigure(1, weight=1)
        principal.grid_columnconfigure(0, weight=1)

        cabecalho = tk.Frame(principal, bg=main_bg, height=52)
        cabecalho.grid(row=0, column=0, sticky="ew")
        cabecalho.grid_propagate(False)
        self.status_label = tk.Label(
            cabecalho, text="Pronto", font=("Segoe UI", 8), fg=suave, bg=main_bg
        )
        self.status_label.pack(side="right", padx=(8, 17))
        self.botao_perfil = tk.Canvas(
            cabecalho,
            width=132,
            height=34,
            bg=main_bg,
            highlightthickness=0,
            cursor="hand2",
        )
        self._pilula(self.botao_perfil, 1, 1, 131, 33, 16, painel, "#e6e3dc", 1)
        self.texto_perfil_id = self.botao_perfil.create_text(
            66, 17, text=self._texto_perfil(), fill="#59574f", font=("Segoe UI", 8)
        )
        self.botao_perfil.bind("<Button-1>", self.alterar_perfil)
        self.botao_perfil.pack(side="right", padx=(0, 16), pady=8)

        conversa = tk.Frame(principal, bg=main_bg)
        conversa.grid(row=1, column=0, sticky="nsew")
        conversa.grid_rowconfigure(0, weight=1)
        conversa.grid_columnconfigure(0, weight=1)

        self.chat = tk.Text(
            conversa,
            bg=main_bg,
            fg=texto,
            insertbackground=texto,
            font=("Segoe UI", 10),
            wrap="word",
            relief="flat",
            borderwidth=0,
            padx=100,
            pady=25,
            spacing1=5,
            spacing3=8,
            state="disabled",
            cursor="arrow",
            selectbackground="#dedbd2",
        )
        self.chat.grid(row=0, column=0, sticky="nsew")
        self.chat.tag_configure("autor_usuario", font=("Segoe UI", 9, "bold"),
                                foreground="#5d5a53", spacing1=16, spacing3=4)
        self.chat.tag_configure("autor_jarvis", font=("Segoe UI", 9, "bold"),
                                foreground="#292825", spacing1=16, spacing3=4)
        self.chat.tag_configure("mensagem", font=("Segoe UI", 10), foreground=texto,
                                lmargin1=0, lmargin2=0, spacing3=10)
        self.chat_scroll = ttk.Scrollbar(conversa, orient="vertical", command=self.chat.yview)
        self.chat.configure(yscrollcommand=self.chat_scroll.set)
        self.chat_scroll.grid(row=0, column=1, sticky="ns")
        self.chat_visible = True

        self.boas_vindas = tk.Frame(conversa, bg=main_bg)
        self.boas_vindas.place(relx=0.5, rely=0.47, anchor="center")
        icone = tk.Canvas(self.boas_vindas, width=36, height=36, bg=main_bg, highlightthickness=0)
        icone.pack(anchor="w", pady=(0, 15))
        self._pilula(icone, 1, 1, 35, 35, 9, "#191918")
        icone.create_text(18, 18, text="N", fill="#ffffff", font=("Segoe UI", 13, "bold"))
        tk.Label(self.boas_vindas, text="Ol" + chr(225) + ", Mateus",
                 font=("Segoe UI", 9), fg=suave, bg=main_bg, anchor="w").pack(anchor="w")
        tk.Label(self.boas_vindas, text="Como posso ajudar hoje?",
                 font=("Segoe UI", 25), fg=texto, bg=main_bg, anchor="w").pack(
            anchor="w", pady=(5, 8)
        )
        tk.Label(
            self.boas_vindas,
            text="Converse, crie e descubra novas ideias. Escreva, fale ou mostre o que\nest" + chr(225) + " pensando.",
            font=("Segoe UI", 9), fg=suave, bg=main_bg, justify="left", anchor="w",
        ).pack(anchor="w")

        rodape = tk.Frame(principal, bg=main_bg)
        rodape.grid(row=2, column=0, sticky="ew", padx=125, pady=(8, 5))
        rodape.grid_columnconfigure(0, weight=1)
        self.entrada_frame = tk.Canvas(rodape, height=54, bg=main_bg, highlightthickness=0)
        self.entrada_frame.grid(row=0, column=0, sticky="ew")
        self.entrada = tk.Entry(
            self.entrada_frame, bg=painel, fg=texto, insertbackground=texto,
            font=("Segoe UI", 9), relief="flat", borderwidth=0,
        )
        self.entrada.insert(0, "Escreva sua mensagem...")
        self.entrada.configure(fg="#aaa79f")
        self.entrada.bind("<FocusIn>", lambda evento: self.limpar_placeholder())
        self.entrada.bind("<Return>", lambda evento: self.enviar_texto())
        self.entrada_window = self.entrada_frame.create_window(
            55, 27, window=self.entrada, anchor="w", width=250, height=30
        )

        self.botao_print = tk.Canvas(self.entrada_frame, width=34, height=34,
                                     bg=painel, highlightthickness=0, cursor="hand2")
        self.botao_print.create_text(17, 17, text=chr(128247), font=("Segoe UI Emoji", 13), fill="#55534d")
        self.botao_print.bind("<Button-1>", lambda evento: self.iniciar_analise_print())
        self.botao_print_window = self.entrada_frame.create_window(
            27, 27, window=self.botao_print, anchor="center"
        )

        self.botao_voz = tk.Canvas(self.entrada_frame, width=34, height=34,
                                   bg=painel, highlightthickness=0, cursor="hand2")
        self.botao_voz.create_text(17, 17, text=chr(127908), font=("Segoe UI Emoji", 13), fill="#55534d")
        self.botao_voz.bind("<Button-1>", lambda evento: self.iniciar_voz())
        self.botao_voz_window = self.entrada_frame.create_window(
            0, 27, window=self.botao_voz, anchor="center"
        )

        self.botao_enviar = tk.Canvas(self.entrada_frame, width=34, height=34,
                                      bg=painel, highlightthickness=0, cursor="hand2")
        self.botao_enviar.create_oval(1, 1, 33, 33, fill="#d8d5ce", outline="")
        self.botao_enviar.create_text(17, 16, text=chr(8593), fill="#ffffff",
                                      font=("Segoe UI", 15, "bold"))
        self.botao_enviar.bind("<Button-1>", lambda evento: self.enviar_texto())
        self.botao_enviar_window = self.entrada_frame.create_window(
            0, 27, window=self.botao_enviar, anchor="center"
        )
        self.entrada_frame.bind("<Configure>", self._desenhar_compositor)
        self._desenhar_compositor()

        ferramentas = tk.Frame(rodape, bg=main_bg)
        ferramentas.grid(row=1, column=0, sticky="w", pady=(3, 0))
        self.botao_aula = tk.Button(
            ferramentas, text="Gravar aula", command=self.iniciar_aula_teams,
            bg=main_bg, fg="#77746d", activebackground="#efeee9",
            activeforeground=texto, relief="flat", font=("Segoe UI", 7),
            padx=5, pady=2, cursor="hand2",
        )
        self.botao_aula.pack(side="left")
        self.botao_aula.configure(state="disabled")
        self.botao_print.configure(state="disabled")

        self.botao_indexar = tk.Button(
            ferramentas,
            text="Indexar pastas",
            command=self.selecionar_raizes_indexacao,
            bg=main_bg,
            fg="#77746d",
            activebackground="#efeee9",
            activeforeground=texto,
            relief="flat",
            font=("Segoe UI", 7),
            padx=5,
            pady=2,
            cursor="hand2",
            state="disabled" if self.perfil_atual == ("P" + chr(250) + "blico") else "normal",
        )
        self.botao_indexar.pack(side="left")
        self.botao_cancelar_indexacao = tk.Button(
            ferramentas,
            text="Cancelar indexacao",
            command=self.cancelar_indexacao,
            bg=main_bg,
            fg="#77746d",
            activebackground="#efeee9",
            activeforeground=texto,
            relief="flat",
            font=("Segoe UI", 7),
            padx=5,
            pady=2,
            cursor="hand2",
            state="disabled",
        )
        self.botao_cancelar_indexacao.pack(side="left")
        self.indexacao_status = tk.Label(
            ferramentas,
            text="Indice local nao iniciado",
            font=("Segoe UI", 7),
            fg=suave,
            bg=main_bg,
            anchor="w",
        )
        self.indexacao_status.pack(side="left", padx=(6, 0))

        tk.Label(
            principal,
            text="O Jarvis pode cometer erros. Verifique informacoes importantes.",
            font=("Segoe UI", 7), fg="#aaa79f", bg=main_bg,
        ).grid(row=3, column=0, pady=(0, 7))

    @staticmethod
    def _pilula(canvas, x1, y1, x2, y2, raio, preenchimento, contorno=None, largura=1):
        pontos = []
        cantos = (
            (x2 - raio, y1 + raio, -90, 0),
            (x2 - raio, y2 - raio, 0, 90),
            (x1 + raio, y2 - raio, 90, 180),
            (x1 + raio, y1 + raio, 180, 270),
        )
        for cx, cy, inicio, fim in cantos:
            for passo in range(9):
                angulo = math.radians(inicio + (fim - inicio) * passo / 8)
                pontos.extend((cx + raio * math.cos(angulo),
                               cy + raio * math.sin(angulo)))
        return canvas.create_polygon(
            *pontos,
            smooth=False,
            fill=preenchimento,
            outline=contorno or preenchimento,
            width=largura,
            tags=("forma",),
        )

    def _texto_perfil(self):
        nome = "P" + chr(250) + "blico" if self.perfil_atual == ("P" + chr(250) + "blico") else "Privado"
        icone = chr(127760) if self.perfil_atual == ("P" + chr(250) + "blico") else chr(128274)
        return f"{icone}  {nome}  v"

    def _desenhar_botao_nova_conversa(self, hover=False):
        canvas = self.botao_nova_conversa
        canvas.delete("all")
        preenchimento = "#e9e7e1" if hover else "#faf9f6"
        self._pilula(canvas, 1, 1, 217, 39, 10, preenchimento, "#e4e1d9", 1)
        canvas.create_text(17, 20, text=chr(9998), anchor="w", fill="#646159",
                           font=("Segoe UI Symbol", 11))
        canvas.create_text(38, 20, text="Nova conversa", anchor="w", fill="#34332f",
                           font=("Segoe UI", 9))

    def _desenhar_compositor(self, evento=None):
        if not hasattr(self, "entrada_frame") or not hasattr(self, "botao_enviar_window"):
            return
        canvas = self.entrada_frame
        largura = max(canvas.winfo_width(), 250)
        altura = max(canvas.winfo_height(), 54)
        canvas.delete("forma")
        self._pilula(canvas, 1, 1, largura - 1, altura - 1, altura / 2,
                     "#ffffff", "#e3e0d9", 1)
        canvas.tag_lower("forma")
        canvas.coords(self.entrada_window, 55, altura / 2)
        canvas.itemconfigure(self.entrada_window, width=max(80, largura - 155))
        canvas.coords(self.botao_print_window, 27, altura / 2)
        canvas.coords(self.botao_voz_window, largura - 77, altura / 2)
        canvas.coords(self.botao_enviar_window, largura - 31, altura / 2)

    def limpar_placeholder(self):
        if self.entrada.get() == "Escreva sua mensagem...":
            self.entrada.delete(0, "end")
        self.entrada.configure(fg="#282724")

    def alterar_perfil(self, evento=None):
        perfil_publico_atual = self.perfil_atual == ("P" + chr(250) + "blico")
        senha = simpledialog.askstring(
            "Trocar perfil",
            "Digite a senha para trocar de perfil:",
            show="*",
            parent=self.root,
        )
        senha_valida = senha is not None and hmac.compare_digest(
            hashlib.sha256(senha.encode("utf-8")).hexdigest(),
            HASH_SENHA_PERFIL,
        )
        if not senha_valida:
            if senha is not None:
                messagebox.showerror(
                    "Senha incorreta",
                    "A senha informada nao esta correta.",
                    parent=self.root,
                )
            return

        publico = not perfil_publico_atual
        self.perfil_atual = ("P" + chr(250) + "blico") if publico else "Privado"
        if publico:
            self._cancelar_indexacoes_ativas()
        estado = "disabled" if publico else "normal"
        self.botao_aula.configure(state=estado)
        self.botao_print.configure(state=estado)
        if hasattr(self, "botao_indexar"):
            self.botao_indexar.configure(state=estado)
        self.botao_perfil.itemconfigure(self.texto_perfil_id, text=self._texto_perfil())
        self.atualizar_status(("Perfil p" + chr(250) + "blico") if publico else "Perfil privado")

    def atualizar_status(self, estado, descricao=""):
        if not hasattr(self, "status_label"):
            return
        texto = estado.upper()
        if "ERRO" in texto:
            cor = "#f28b82"
        elif "OUVINDO" in texto or "TRANSCR" in texto:
            cor = "#a8c7fa"
        elif "PENSANDO" in texto or "EXECUTANDO" in texto or "PROCESSANDO" in texto:
            cor = "#e3c27a"
        else:
            cor = "#a0a0a0"
        self.root.after(0, lambda: self.status_label.configure(text=estado, fg=cor))

    def atualizar_estado(self, estado):
        texto = estado.upper()
        if "ERRO" in texto:
            status = "Erro"
        elif "OUVINDO" in texto:
            status = "Ouvindo..."
        elif "TRANSCR" in texto:
            status = "Transcrevendo..."
        elif "PENSANDO" in texto:
            status = "Pensando..."
        elif "EXECUTANDO" in texto:
            status = "Executando..."
        elif "FALANDO" in texto:
            status = "Falando..."
        elif "PROCESSANDO" in texto:
            status = "Processando"
        else:
            status = "Pronto"
        self.atualizar_status(status)

    def selecionar_raizes_indexacao(self):
        """Seleciona explicitamente uma ou mais pastas para indexacao local."""
        if self._closing:
            return None
        if self.perfil_atual == ("P" + chr(250) + "blico"):
            self.indexacao_status.configure(text="Indexacao disponivel somente no perfil privado")
            return None

        roots = []
        while True:
            selected = filedialog.askdirectory(
                parent=self.root,
                title="Selecione uma pasta para o indice local",
                mustexist=True,
            )
            if not selected:
                break
            roots.append(selected)
            if not messagebox.askyesno(
                "Selecionar raizes",
                "Deseja adicionar outra pasta ao indice?",
                parent=self.root,
            ):
                break
        if not roots:
            return None
        return self.iniciar_indexacao(roots)

    def iniciar_indexacao(self, roots):
        """Inicia start_background sem executar leitura de diretorios na UI."""
        if self._closing:
            return None
        if self.perfil_atual == ("P" + chr(250) + "blico"):
            self.indexacao_status.configure(text="Indexacao disponivel somente no perfil privado")
            return None

        unique_roots = []
        seen = set()
        for root in roots:
            value = os.path.abspath(os.path.expanduser(os.fspath(root)))
            key = os.path.normcase(value)
            if key not in seen:
                seen.add(key)
                unique_roots.append(value)
        if not unique_roots:
            self.indexacao_status.configure(text="Selecione pelo menos uma pasta")
            return None

        job_key = uuid.uuid4().hex
        with self._index_progress_lock:
            self._index_progress_latest = None
            self._index_progress_by_job.pop(job_key, None)
        try:
            job = self.file_indexer.start_background(
                unique_roots,
                progress_callback=lambda progress, key=job_key: self._receber_progresso_indexacao(progress, key),
                completion_callback=lambda completed, key=job_key: self._receber_conclusao_indexacao(key, completed),
                incremental=True,
                include_protected_roots=False,
            )
        except OverlappingScanError as error:
            self.indexacao_status.configure(text=f"Raiz já coberta por outra indexação: {str(error)[:100]}")
            return None
        except Exception as error:
            logging.exception("Nao foi possivel iniciar a indexacao local")
            self.indexacao_status.configure(text=f"Falha ao iniciar: {type(error).__name__}")
            return None

        self._index_jobs[job_key] = job
        self._index_job = job
        self.botao_indexar.configure(state="normal")
        self.botao_cancelar_indexacao.configure(state="normal")
        self.indexacao_status.configure(text=f"Indexação em segundo plano iniciada ({len(self._index_jobs)} ativa(s))")
        self._agendar_poll_indexacao()
        return job

    def _receber_progresso_indexacao(self, progress: ScanProgress, job_id=None):
        """Callback da thread do indexador; nao acessa widgets Tkinter."""
        with self._index_progress_lock:
            if self._closing:
                return
            if job_id is None:
                self._index_progress_latest = progress
            else:
                self._index_progress_by_job[job_id] = progress

    def _receber_conclusao_indexacao(self, job_id, job):
        """Registra conclusão sem acessar Tk; o loop principal renderiza o estado."""
        with self._index_progress_lock:
            if self._closing:
                return
            if job_id not in self._index_jobs:
                return
            self._index_completion_by_job[job_id] = (job.state, job.error)

    def _agendar_poll_indexacao(self):
        if self._closing or self._index_poll_scheduled:
            return
        self._index_poll_scheduled = True
        self.root.after(150, self._poll_indexacao)

    def _poll_indexacao(self):
        """Atualiza a interface na thread Tk e finaliza o estado do job."""
        self._index_poll_scheduled = False
        if self._closing:
            return
        with self._index_progress_lock:
            jobs = dict(self._index_jobs)
            progress_by_job = dict(self._index_progress_by_job)
            legacy_progress = self._index_progress_latest

        # Compatibilidade com instâncias antigas ou chamadas de teste que
        # ainda atribuem diretamente ao campo singular.
        if not jobs and self._index_job is not None:
            jobs = {"legacy": self._index_job}

        completed = []
        active = []
        for job_id, job in jobs.items():
            if job.done:
                completed.append((job_id, job))
            else:
                active.append((job_id, job))

        if active:
            job_id, job = active[-1]
            progress = progress_by_job.get(job_id, legacy_progress if job_id == "legacy" else None)
        elif completed:
            job_id, job = completed[-1]
            progress = progress_by_job.get(job_id, legacy_progress if job_id == "legacy" else None)
        else:
            progress = legacy_progress

        if active and progress is not None:
            current = Path(progress.current_path).name if progress.current_path else ""
            detail = f" — {current}" if current else ""
            self.indexacao_status.configure(
                text=(
                    f"{len(active)} indexação(ões): {progress.processed} visitados, "
                    f"{progress.discovered} registros, {progress.skipped} ignorados, "
                    f"{progress.errors} erros{detail}"
                )
            )
        elif completed:
            job_id, job = completed[-1]
            if job.error is not None:
                detail = str(job.error).strip() or type(job.error).__name__
                self.indexacao_status.configure(text=f"Indexacao falhou: {detail[:120]}")
            else:
                database = job.result or {}
                total = sum(len(database.get(bucket, [])) for bucket in ("applications", "files", "folders"))
                errors = len(database.get("errors", []))
                cancelled = (
                    getattr(job, "state", None) == ScanJobState.CANCELLED
                    or (progress is not None and progress.cancelled)
                )
                if cancelled:
                    message = f"Indexacao cancelada; indice preservado ({total} registros)"
                else:
                    message = f"Indexacao concluida ({total} registros)"
                if errors:
                    message += f", {errors} erros ou pastas indisponiveis"
                self.indexacao_status.configure(text=message)

        for job_id, _job in completed:
            if job_id != "legacy":
                self._index_jobs.pop(job_id, None)
            with self._index_progress_lock:
                self._index_progress_by_job.pop(job_id, None)
                self._index_completion_by_job.pop(job_id, None)
        self._index_job = active[-1][1] if active else None
        self.botao_indexar.configure(
            state="normal" if self.perfil_atual != ("P" + chr(250) + "blico") else "disabled"
        )
        if active:
            self.botao_cancelar_indexacao.configure(state="normal")
            self._agendar_poll_indexacao()
        else:
            self.botao_cancelar_indexacao.configure(state="disabled")
            if not completed:
                self.indexacao_status.configure(text="Nenhuma indexação ativa")

    def cancelar_indexacao(self, job_id=None):
        jobs = getattr(self, "_index_jobs", {})
        if job_id is not None:
            job = jobs.get(job_id)
        else:
            active_jobs = [current for current in jobs.values() if not current.done]
            job = active_jobs[-1] if active_jobs else self._index_job
        if job is None or job.done:
            return False
        cancelled = bool(job.cancel())
        if cancelled and not self._closing:
            self.botao_cancelar_indexacao.configure(state="disabled")
            self.indexacao_status.configure(text="Cancelamento solicitado; registros anteriores serao preservados")
        return cancelled

    def _cancelar_indexacoes_ativas(self):
        jobs = list(getattr(self, "_index_jobs", {}).values())
        if not jobs and self._index_job is not None:
            jobs = [self._index_job]
        for job in jobs:
            if not job.done:
                job.cancel()

    def fechar(self):
        """Cancela indexações e fecha a janela após uma espera cooperativa limitada."""
        if self._closing:
            return False
        self._closing = True
        self._close_deadline = time.monotonic() + 2.0
        self._cancelar_indexacoes_ativas()
        self._aguardar_indexacoes_ao_fechar()
        return True

    def _aguardar_indexacoes_ao_fechar(self):
        jobs = list(getattr(self, "_index_jobs", {}).values())
        if not jobs and self._index_job is not None:
            jobs = [self._index_job]
        if any(not job.done for job in jobs) and time.monotonic() < self._close_deadline:
            try:
                self.root.after(50, self._aguardar_indexacoes_ao_fechar)
            except tk.TclError:
                pass
            return
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def nova_conversa(self):
        with self.contexto_intencoes_lock:
            task_id = self.contexto_intencoes.active_task_id
            self.contexto_intencoes.clear()
        if task_id:
            task = self.task_manager.get(task_id)
            if task and task.status in {TaskStatus.WAITING_INFO, TaskStatus.INTERPRETED}:
                self._limpar_confirmacao_pendente(task, self.perfil_atual)
                self.task_manager.cancel(task_id, "conversation context cleared")
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")
        with self._conversation_message_lock:
            self.conversation_id = None
            self.conversation_messages = []
            self._conversation_message_keys.clear()
        self.chat_visible = True
        self.boas_vindas.place(relx=0.5, rely=0.47, anchor="center")
        self.entrada.delete(0, "end")
        self.entrada.focus_set()
        self.atualizar_status("Nova conversa")

    def iniciar_tarefa(self):
        with self.tarefas_lock:
            self.tarefas_ativas += 1
            tarefas = self.tarefas_ativas

        self.atualizar_estado(f"🟡 PROCESSANDO ({tarefas})")

    def finalizar_tarefa(self):
        with self.tarefas_lock:
            self.tarefas_ativas = max(0, self.tarefas_ativas - 1)
            tarefas = self.tarefas_ativas

        if tarefas == 0:
            self.atualizar_estado("🟢 ONLINE")
        else:
            self.atualizar_estado(f"🟡 PROCESSANDO ({tarefas})")

    # ======================================================
    # CHAT
    # ======================================================

    def _ensure_conversation(self):
        if getattr(self, "conversation_id", None):
            return self.conversation_id
        conversation = self.conversation_store.create()
        self.conversation_id = conversation.conversation_id
        return self.conversation_id

    def _persist_message_async(self, conversation_id, author, content, message_id):
        def persist():
            try:
                self.conversation_store.append_message(
                    conversation_id, author, content, message_id=message_id
                )
                self.root.after(0, self.atualizar_conversas_recentes)
            except Exception:
                logging.exception("Falha ao persistir mensagem da conversa %s", conversation_id)
        self.persistence_executor.submit(persist)

    def atualizar_conversas_recentes(self):
        if not hasattr(self, "recentes_frame"):
            return
        for child in self.recentes_frame.winfo_children():
            child.destroy()
        try:
            recentes = self.conversation_store.list()
        except Exception:
            logging.exception("Falha ao carregar conversas recentes")
            recentes = []
        if not recentes:
            self.recentes_vazio = tk.Label(
                self.recentes_frame, text="Suas conversas aparecerao aqui.",
                font=("Segoe UI", 8), fg="#85837c", bg="#f1f0eb",
                anchor="w", wraplength=195, justify="left",
            )
            self.recentes_vazio.pack(fill="x", padx=10, pady=4)
            return
        for item in recentes[:20]:
            title = item.get("title") or "Nova conversa"
            button = tk.Button(
                self.recentes_frame, text=title, anchor="w", relief="flat",
                bg="#f1f0eb", activebackground="#e9e7e1", fg="#4f4d47",
                font=("Segoe UI", 8), cursor="hand2", padx=8, pady=4,
                command=lambda cid=item["conversation_id"]: self.abrir_conversa(cid),
            )
            button.pack(fill="x", pady=1)
            button.bind("<Double-Button-1>", lambda evento, cid=item["conversation_id"]: self.renomear_conversa(cid))
            button.bind("<Button-3>", lambda evento, cid=item["conversation_id"]: self._menu_conversa(evento, cid))

    def _menu_conversa(self, evento, conversation_id):
        menu = tk.Menu(self.root, tearoff=False)
        menu.add_command(label="Renomear", command=lambda: self.renomear_conversa(conversation_id))
        menu.add_command(label="Excluir", command=lambda: self.excluir_conversa(conversation_id))
        menu.tk_popup(evento.x_root, evento.y_root)

    def abrir_conversa(self, conversation_id):
        def load():
            try:
                conversation = self.conversation_store.load(conversation_id)
                self.root.after(0, lambda: self._aplicar_conversa_carregada(conversation))
            except Exception:
                logging.exception("Falha ao abrir conversa %s", conversation_id)
        self.persistence_executor.submit(load)

    def _aplicar_conversa_carregada(self, conversation):
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")
        with self._conversation_message_lock:
            self.conversation_id = conversation.conversation_id
            self.conversation_messages = [
                {"author": message.author, "content": message.content}
                for message in conversation.messages
            ]
            self._conversation_message_keys = {
                (conversation.conversation_id, item["author"], item["content"])
                for item in self.conversation_messages
            }
        self.chat_visible = True
        self.boas_vindas.place_forget()
        for message in conversation.messages:
            self._render_message(message.author, message.content)
        with self.contexto_intencoes_lock:
            self.contexto_intencoes.clear()
        self.atualizar_status("Conversa carregada")

    def renomear_conversa(self, conversation_id):
        try:
            atual = self.conversation_store.load(conversation_id, include_deleted=True)
        except Exception:
            return
        title = simpledialog.askstring("Renomear conversa", "Novo nome:", initialvalue=atual.title, parent=self.root)
        if title is None:
            return
        future = self.persistence_executor.submit(self.conversation_store.rename, conversation_id, title)
        future.add_done_callback(lambda _: self.root.after(0, self.atualizar_conversas_recentes))

    def excluir_conversa(self, conversation_id):
        if not messagebox.askyesno("Excluir conversa", "Mover esta conversa para a lixeira?", parent=self.root):
            return
        future = self.persistence_executor.submit(self.conversation_store.delete, conversation_id)
        future.add_done_callback(lambda _: self.root.after(0, self.atualizar_conversas_recentes))
        if conversation_id == getattr(self, "conversation_id", None):
            self.nova_conversa()

    def _render_message(self, autor, mensagem):
        if self.chat_visible:
            self.boas_vindas.place_forget()
            self.chat_visible = False
        self.chat.configure(state="normal")
        if autor.casefold() in {"voc", "você", "voce", "user", "usuário", "usuario"}:
            nome, tag_autor = "Voc" + chr(234), "autor_usuario"
        else:
            nome, tag_autor = "Jarvis", "autor_jarvis"
        self.chat.insert("end", nome + "\n", tag_autor)
        self.chat.insert("end", str(mensagem) + "\n", "mensagem")
        self.chat.see("end")
        self.chat.configure(state="disabled")

    def adicionar_mensagem(self, autor, mensagem):
        logging.info("TEXTO | %s", mensagem)
        if not hasattr(self, "conversation_store"):
            return self._render_message(autor, mensagem)
        conversation_id = self._ensure_conversation()
        canonical_author = "user" if autor.casefold() in {"voc", "você", "voce", "user", "usuário", "usuario"} else "assistant"
        content = str(mensagem)
        key = (conversation_id, canonical_author, content)
        with self._conversation_message_lock:
            if key in self._conversation_message_keys:
                return
            self._conversation_message_keys.add(key)
            self.conversation_messages.append({"author": canonical_author, "content": content})
        self._render_message(autor, content)
        self._persist_message_async(conversation_id, canonical_author, content, str(uuid.uuid4()))

    def _perguntar_com_contexto(self, texto):
        lock = getattr(self, "_conversation_message_lock", None)
        if lock is None:
            return perguntar(texto)
        with lock:
            messages = list(getattr(self, "conversation_messages", []))
        if not messages:
            return perguntar(texto)
        selected = []
        first_user = next((item for item in messages if item["author"] == "user"), None)
        if first_user:
            selected.append(first_user)
        for item in reversed(messages):
            if item not in selected and len(selected) < 24:
                selected.append(item)
        selected_ids = {id(item) for item in selected}
        selected = [item for item in messages if id(item) in selected_ids]
        linhas, total = [], 0
        for item in selected:
            if linhas and total + len(item["content"]) > 9000:
                continue
            papel = "Usuário" if item["author"] == "user" else "Jarvis"
            linhas.append(f"{papel}: {item['content']}")
            total += len(item["content"])
        contexto = "\n".join(linhas)
        memorias = []
        try:
            memorias = self.memory_store.search(texto, limit=4)
        except Exception:
            logging.exception("Falha ao recuperar memórias contextuais")
        memoria_texto = "\n".join(
            f"- ({item.get('kind', 'information')}) {item['content']}"
            for item in memorias
        ) or "Nenhuma memória permanente relevante encontrada."
        return perguntar(
            f"Histórico recente da conversa:\n{contexto}\n\n"
            f"Memórias permanentes relevantes:\n{memoria_texto}\n\n"
            f"Mensagem atual do usuário:\n{texto}"
        )

    # ======================================================
    # TEXTO
    # ======================================================

    def enviar_texto(self):
        texto = self.entrada.get().strip()

        if not texto or texto == "Escreva sua mensagem...":
            return

        self.entrada.delete(0, "end")
        self.adicionar_mensagem("VOCÊ", texto)
        self.iniciar_tarefa()
        perfil = self.perfil_atual
        self.executor.submit(self.processar_texto, texto, perfil)

    # ======================================================
    # PROCESSAR TEXTO
    # ======================================================

    def _registrar_tarefa(self, texto, interpretacao):
        tarefa, criada = self.task_manager.create(texto)
        if not criada:
            return tarefa, False
        if interpretacao.intent == "sequence":
            etapas = [acao.to_dict() for acao in interpretacao.actions]
        elif interpretacao.is_action:
            etapas = [interpretacao.to_dict()]
        else:
            etapas = []
        self.task_manager.interpret(tarefa.task_id, interpretacao.to_dict(), etapas)
        with self.contexto_intencoes_lock:
            self.contexto_intencoes.set_active_task(tarefa.task_id)
        return self.task_manager.get(tarefa.task_id), True

    @staticmethod
    def _intent_from_task_step(step):
        dados = step.intent
        return Intent(
            intent=dados.get("intent", "unknown"),
            category=dados.get("category", "other"),
            application=dados.get("application"),
            entities=dict(dados.get("entities") or {}),
            language=dados.get("language", "pt-BR"),
            confidence=dados.get("confidence", 0.0),
            requires_clarification=dados.get("requires_clarification", False),
            is_action=dados.get("is_action", True),
            canonical_command=dados.get("canonical_command"),
            reason=dados.get("reason"),
        )

    @staticmethod
    def _pergunta_da_etapa(intent):
        if intent.reason == "missing_track":
            return "Qual música você quer tocar?"
        if intent.reason in {"missing_platform", "missing_track_or_platform"}:
            return "Em qual aplicativo você quer tocar essa música: Spotify ou YouTube?"
        if intent.reason == "generic_track":
            return "Você quer escolher uma música ou continuar a reprodução atual?"
        return "Que informação falta para eu continuar?"

    @staticmethod
    def _resultado_indica_falha(resultado):
        if resultado is None or resultado is False:
            return True
        if not isinstance(resultado, str):
            return False
        texto = resultado.strip().casefold()
        if texto.startswith(("pesquisa concluida:", "consulta de unidades concluida:")):
            return False
        return texto.startswith((
            "erro:", "erro ao", "error:", "error while", "failed:", "failed to",
            "falha:", "falha ao", "não foi possível", "nao foi possivel",
            "não consegui", "nao consegui", "exception:",
        )) or any(marker in texto for marker in (
            "não consegui", "nao consegui", "não encontrei", "nao encontrei",
            "não reconheci", "nao reconheci", "não está em execução", "nao esta em execucao",
            "ainda há janela", "ainda ha janela", "não localizei", "nao localizei",
            "não confirmei", "nao confirmei", "disponível somente no perfil",
            "disponivel somente no perfil", "dispositivo de áudio", "dispositivo de audio",
            "não está aberto", "nao esta aberto", "não está em execução", "nao esta em execucao",
            "não vou encerrar", "nao vou encerrar", "não encerrei", "nao encerrei",
        ))

    @staticmethod
    def _eh_pedido_de_confirmacao(resultado):
        if not isinstance(resultado, str):
            return False
        texto = resultado.casefold()
        return "confirma" in texto and ("responda sim" in texto or "yes or no" in texto or "confirm" in texto)

    def _limpar_confirmacao_pendente(self, tarefa, perfil):
        if perfil == "Público" or not tarefa:
            return
        if any(step.awaiting_confirmation for step in tarefa.steps):
            # A resposta negativa limpa a confirmação global legada sem executar
            # a operação que estava aguardando consentimento.
            executar_comando("não")

    def _executar_etapas_da_tarefa(self, task_id, perfil, indices=None, intents=None):
        tarefa = self.task_manager.get(task_id)
        if tarefa is None:
            return "Não encontrei essa tarefa."
        indices = list(range(len(tarefa.steps))) if indices is None else list(indices)
        respostas = []
        for index in indices:
            with self.task_manager.execution_lock:
                confirmation = self.task_manager.pending_confirmation()
                if confirmation and confirmation[0].task_id != task_id:
                    task_confirmation, _ = confirmation
                    with self.contexto_intencoes_lock:
                        self.contexto_intencoes.set_active_task(task_confirmation.task_id)
                    respostas.append(task_confirmation.clarification or "Responda à confirmação pendente antes de iniciar outra ação.")
                    break
                tarefa = self.task_manager.get(task_id)
                etapa = tarefa.steps[index]
                if etapa.status == StepStatus.COMPLETED:
                    continue
                intent = None
                if isinstance(intents, dict):
                    intent = intents.get(index)
                elif isinstance(intents, (list, tuple)) and index < len(intents):
                    intent = intents[index]
                intent = intent or self._intent_from_task_step(etapa)
                if etapa.status == StepStatus.WAITING_INFO or not etapa.command:
                    pergunta = tarefa.clarification or self._pergunta_da_etapa(intent)
                    self.task_manager.wait_for_info(task_id, pergunta, index)
                    with self.contexto_intencoes_lock:
                        self.contexto_intencoes.ask(intent)
                    respostas.append(pergunta)
                    break
                if not self.task_manager.start_step(task_id, index):
                    respostas.append("Essa etapa já está em execução ou não está pronta para ser retomada.")
                    break
                try:
                    texto_execucao = etapa.resume_text or etapa.command
                    if intent.category == "file":
                        resultado = (
                            executar_comando_publico(texto_execucao, intent=intent)
                            if perfil == "Público"
                            else executar_comando(texto_execucao, intent=intent)
                        )
                    else:
                        resultado = (
                            executar_comando_publico(texto_execucao)
                            if perfil == "Público"
                            else executar_comando(texto_execucao)
                        )
                    if self._eh_pedido_de_confirmacao(resultado):
                        self.task_manager.wait_for_confirmation(task_id, resultado, index)
                        respostas.append(str(resultado))
                        break
                    if self._resultado_indica_falha(resultado):
                        mensagem_erro = f"Nenhum executor confirmou a etapa: {etapa.command}"
                        detalhe = resultado if resultado else mensagem_erro
                        self.task_manager.fail_step(task_id, index, str(detalhe))
                        respostas.append(mensagem_erro)
                        break
                    self.task_manager.complete_step(task_id, index, resultado)
                    if intent.application:
                        self.task_manager.add_reference(task_id, intent.application, intent.application)
                    for name, value in intent.entities.items():
                        if isinstance(value, (str, int, float)):
                            self.task_manager.add_reference(task_id, str(value), f"{name}:{intent.application or ''}")
                    with self.contexto_intencoes_lock:
                        if self.contexto_intencoes.active_task_id == task_id:
                            self.contexto_intencoes.remember(intent)
                    respostas.append(str(resultado))
                except Exception as erro:
                    self.task_manager.fail_step(task_id, index, str(erro))
                    raise
        return "\n".join(respostas) or "A tarefa já foi concluída."

    def processar_texto(self, texto, perfil=None):
        task_id = None
        try:
            perfil = perfil or self.perfil_atual
            with self.contexto_intencoes_lock:
                contexto_expirou = self.contexto_intencoes.expire_if_stale()
                task_expirada = self.contexto_intencoes.expired_task_id if contexto_expirou else None
                interpretacao = self.contexto_intencoes.resolve(texto)
            if task_expirada:
                tarefa_expirada = self.task_manager.get(task_expirada)
                if tarefa_expirada and tarefa_expirada.status in {TaskStatus.WAITING_INFO, TaskStatus.INTERPRETED}:
                    self._limpar_confirmacao_pendente(tarefa_expirada, perfil)
                    self.task_manager.cancel(task_expirada, "conversation context expired")
            intent_log = interpretacao.to_dict()
            if interpretacao.category == "memory":
                intent_log["entities"] = {
                    key: value
                    for key, value in interpretacao.entities.items()
                    if key != "value"
                }
            logging.info("INTENT | %s", intent_log)

            pending_confirmation = self.task_manager.pending_confirmation()
            task_with_confirmation, confirmation_step = pending_confirmation or (None, None)
            if task_with_confirmation and confirmation_step:
                task_id = task_with_confirmation.task_id
                with self.contexto_intencoes_lock:
                    self.contexto_intencoes.set_active_task(task_id)
                answer = normalizar_texto(texto)
                if answer in {"sim", "confirmo", "confirmar", "pode", "pode sim", "pode fazer", "fazer"}:
                    with self.task_manager.execution_lock:
                        _, step_index = self.task_manager.approve_confirmation(task_id, answer)
                        resposta = self._executar_etapas_da_tarefa(task_id, perfil, [step_index])
                elif answer in {"não", "nao", "cancela", "cancele", "cancelar", "cancela essa parte", "cancel this part", "cancel that part", "deixa", "never mind", "nevermind"}:
                    with self.task_manager.execution_lock:
                        resultado_cancelamento = executar_comando(texto) if perfil != "Público" else None
                        self.task_manager.cancel(task_id, "user declined confirmation", step_index=confirmation_step.index)
                    with self.contexto_intencoes_lock:
                        self.contexto_intencoes.pending = None
                        self.contexto_intencoes.set_active_task(None)
                    resposta = resultado_cancelamento or "Operação cancelada."
                else:
                    resposta = task_with_confirmation.clarification or "Responda sim ou não para continuar."
                self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                with self.tts_lock:
                    falar(resposta)
                return

            pending_memory = getattr(self, "pending_memory_action", None)
            if pending_memory:
                answer = normalizar_texto(texto)
                affirmative = answer in {"sim", "confirmo", "confirmar", "pode", "pode sim", "pode fazer", "fazer"}
                negative = answer in {"nao", "não", "cancela", "cancelar", "never mind", "nevermind"}
                if affirmative:
                    try:
                        if pending_memory["operation"] == "save":
                            item = self.memory_store.remember(
                                pending_memory["candidate"].content,
                                kind=pending_memory["candidate"].kind,
                                project=pending_memory["candidate"].project,
                                source_conversation_id=getattr(self, "conversation_id", None),
                                tags=pending_memory["candidate"].tags,
                                authorized=True,
                            )
                            resposta = "Memória salva." if item else "Não consegui salvar essa memória."
                        else:
                            resposta = "Memória esquecida." if self.memory_store.forget(pending_memory["memory_id"]) else "Essa memória já não estava salva."
                    except Exception:
                        logging.exception("Falha ao concluir operação de memória")
                        resposta = "Não consegui concluir a alteração da memória."
                    self.pending_memory_action = None
                elif negative:
                    self.pending_memory_action = None
                    resposta = "Não salvei nem removi essa memória."
                else:
                    resposta = "Responda sim ou não para confirmar essa alteração de memória."
                self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                with self.tts_lock:
                    falar(resposta)
                return

            memory_intelligence = getattr(self, "memory_intelligence", None)
            memory_store = getattr(self, "memory_store", None)
            if memory_intelligence and memory_store and perfil != "Público":
                forget_query = memory_intelligence.forget_query(texto)
                if forget_query:
                    matches = memory_store.search(forget_query, limit=2)
                    if not matches:
                        resposta = "Não encontrei uma memória correspondente para esquecer."
                    elif len(matches) > 1:
                        resposta = "Encontrei mais de uma memória correspondente. Seja mais específico."
                    else:
                        self.pending_memory_action = {"operation": "forget", "memory_id": matches[0]["memory_id"]}
                        resposta = f"Encontrei esta memória: {matches[0]['content']}. Confirma que devo esquecê-la? Responda sim ou não."
                    self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                    with self.tts_lock:
                        falar(resposta)
                    return
                candidate = memory_intelligence.extract(texto)
                if candidate:
                    self.pending_memory_action = {"operation": "save", "candidate": candidate}
                    resposta = f"Posso salvar esta informação como memória permanente: {candidate.content}? Responda sim ou não."
                    self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                    with self.tts_lock:
                        falar(resposta)
                    return

            if (
                interpretacao.category == "memory"
                and interpretacao.intent.endswith("preference")
            ) or interpretacao.intent == "list_preferences":
                if perfil == "Público":
                    resposta = "Preferências pessoais só podem ser consultadas ou alteradas no perfil privado."
                    self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                    return
                tarefa, criada = self.task_manager.create(texto)
                task_id = tarefa.task_id
                if not criada:
                    resposta = "Esse pedido de preferência já está sendo processado."
                else:
                    self.task_manager.interpret(task_id, interpretacao.to_dict(), [])
                    with self.contexto_intencoes_lock:
                        self.contexto_intencoes.set_active_task(task_id)
                    operation = interpretacao.entities.get("operation")
                    key = interpretacao.entities.get("key")
                    if operation == "save":
                        value = interpretacao.entities["value"]
                        self.preference_store.save(key, value, authorized=True)
                        resposta = f"Preferência de {key} salva."
                    elif operation == "forget":
                        resposta = (
                            f"Preferência de {key} esquecida."
                            if self.preference_store.forget(key)
                            else f"Não havia preferência de {key} salva."
                        )
                    elif operation == "get":
                        value = self.preference_store.get(key)
                        resposta = f"Sua preferência de {key} é {value}." if value is not None else f"Não há preferência de {key} salva."
                    else:
                        preferences = self.preference_store.list()
                        resposta = (
                            "Preferências salvas: "
                            + "; ".join(f"{name}: {value}" for name, value in preferences.items())
                            if preferences
                            else "Você ainda não salvou preferências."
                        )
                    self.task_manager.complete_without_actions(task_id, resposta)
                self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                with self.tts_lock:
                    falar(resposta)
                return

            if interpretacao.intent == "cancel_task":
                with self.contexto_intencoes_lock:
                    active_id = self.contexto_intencoes.active_task_id
                tarefa = self.task_manager.get(active_id) if active_id else None
                if tarefa and tarefa.status not in {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}:
                    pending = next((step.index for step in reversed(tarefa.steps) if step.status == StepStatus.WAITING_INFO), None)
                    try:
                        self._limpar_confirmacao_pendente(tarefa, perfil)
                        self.task_manager.cancel(active_id, "cancelled by user", step_index=pending)
                        resposta = "A parte pendente foi cancelada; as etapas concluídas foram preservadas."
                    except ValueError:
                        resposta = "A etapa atual já começou e não pode ser interrompida com segurança."
                else:
                    resposta = "Não há tarefa pendente para cancelar."
                with self.contexto_intencoes_lock:
                    self.contexto_intencoes.pending = None
                    self.contexto_intencoes.set_active_task(None)
                self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                return

            if interpretacao.intent == "resume_task":
                with self.contexto_intencoes_lock:
                    active_id = self.contexto_intencoes.active_task_id
                tarefa = self.task_manager.get(active_id) if active_id else None
                if not tarefa:
                    resposta = "Não encontrei uma tarefa interrompida nesta conversa."
                elif tarefa.status == TaskStatus.WAITING_INFO:
                    resposta = tarefa.clarification or "Ainda falta uma informação para continuar."
                elif tarefa.status == TaskStatus.FAILED:
                    pendentes = self.task_manager.recover(active_id)
                    task_id = active_id
                    resposta = self._executar_etapas_da_tarefa(active_id, perfil, pendentes)
                elif tarefa.status == TaskStatus.INTERPRETED:
                    pendentes = [step.index for step in tarefa.steps if step.status != StepStatus.COMPLETED]
                    task_id = active_id
                    resposta = self._executar_etapas_da_tarefa(active_id, perfil, pendentes)
                elif tarefa.status == TaskStatus.RUNNING:
                    resposta = "Essa tarefa ainda está em execução."
                else:
                    resposta = "A última tarefa já foi concluída."
                self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                with self.tts_lock:
                    falar(resposta)
                return

            if interpretacao.intent == "correction":
                with self.contexto_intencoes_lock:
                    active_id = self.contexto_intencoes.active_task_id
                tarefa = self.task_manager.get(active_id) if active_id else None
                if tarefa:
                    self.task_manager.record_correction(active_id, texto)
                    if tarefa.status == TaskStatus.WAITING_INFO:
                        resposta = (
                            "Qual é a outra música ou referência?"
                            if interpretacao.reason == "ambiguous_alternative"
                            else "O que você quer mudar na etapa pendente?"
                        )
                        pending_index = next((step.index for step in reversed(tarefa.steps) if step.status == StepStatus.WAITING_INFO), None)
                        self.task_manager.wait_for_info(active_id, resposta, pending_index)
                    else:
                        resposta = "Entendi. Qual parte você quer alterar?"
                else:
                    resposta = "Entendi. O que você queria que eu fizesse diferente?"
                self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                return

            if interpretacao.intent == "sequence":
                tarefa, criada = self._registrar_tarefa(texto, interpretacao)
                task_id = tarefa.task_id
                if not criada:
                    resposta = (
                        tarefa.clarification
                        or "Esse pedido já está em andamento; não vou repetir as etapas."
                    )
                else:
                    resposta = self._executar_etapas_da_tarefa(
                        task_id, perfil, intents=list(interpretacao.actions)
                    )
                self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                with self.tts_lock:
                    falar(resposta)
                return

            if interpretacao.requires_clarification:
                mensagens = {
                    "missing_track_or_platform": "Você quer tocar uma música específica? Diga o nome ou escolha Spotify/YouTube.",
                    "missing_track": "Qual música você quer tocar?",
                    "missing_platform": "Em qual aplicativo você quer tocar essa música: Spotify ou YouTube?",
                    "generic_track": "Você quer escolher uma música ou continuar a reprodução atual?",
                    "missing_app_context": "Qual aplicativo você quer que eu abra novamente?",
                    "ambiguous_sequence": "Entendi mais de uma ação, mas uma etapa ficou ambígua. Pode reformular em ações separadas?",
                    "ambiguous_reference": "A que aplicativo, item ou ação você está se referindo?",
                    "app_mention_no_action": "O que você quer fazer no Spotify: abrir, tocar ou pesquisar?",
                    "context_repeat": "Não encontrei uma ação anterior para repetir.",
                    "ask_what_to_correct": "Tudo bem. O que você queria que eu fizesse?",
                    "ambiguous_alternative": "Qual é a outra música? Diga o título ou artista.",
                    "no_music_context": (
                        "O que você quer avançar?"
                        if interpretacao.intent == "next_track"
                        else "O que você quer que eu pare?"
                    ),
                }
                # Se a resposta completa a etapa pendente, reaproveita a tarefa
                # existente e só libera essa etapa para execução.
                with self.contexto_intencoes_lock:
                    active_id = self.contexto_intencoes.active_task_id
                active_task = self.task_manager.get(active_id) if active_id else None
                if active_task and active_task.status == TaskStatus.WAITING_INFO:
                    pending_index = next((step.index for step in reversed(active_task.steps) if step.status == StepStatus.WAITING_INFO), None)
                    resposta = mensagens.get(interpretacao.reason, "Preciso de mais detalhes para continuar.")
                    self.task_manager.wait_for_info(active_id, resposta, pending_index)
                    task_id = active_id
                    with self.contexto_intencoes_lock:
                        self.contexto_intencoes.ask(interpretacao)
                else:
                    tarefa, criada = self._registrar_tarefa(texto, interpretacao)
                    task_id = tarefa.task_id
                    resposta = mensagens.get(interpretacao.reason, "Preciso de mais detalhes para fazer isso com segurança.")
                    if interpretacao.is_action and tarefa.steps:
                        index = next((step.index for step in tarefa.steps if step.status == StepStatus.WAITING_INFO), None)
                        self.task_manager.wait_for_info(task_id, resposta, index)
                        with self.contexto_intencoes_lock:
                            self.contexto_intencoes.ask(interpretacao)
                    elif criada:
                        self.task_manager.wait_for_info(task_id, resposta)
                self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                return

            if interpretacao.is_action:
                # Uma resposta que completa a etapa pendente retoma o mesmo ID
                # e executa somente essa etapa; etapas concluídas ficam intactas.
                with self.contexto_intencoes_lock:
                    active_id = self.contexto_intencoes.active_task_id
                active_task = self.task_manager.get(active_id) if active_id else None
                if (
                    interpretacao.category == "music"
                    and active_task
                    and active_task.status == TaskStatus.WAITING_INFO
                ):
                    tarefa, index = self.task_manager.fulfill_pending(active_id, texto, interpretacao.to_dict())
                    task_id = tarefa.task_id
                    resposta = self._executar_etapas_da_tarefa(
                        task_id, perfil, [index], intents={index: interpretacao}
                    )
                else:
                    tarefa, criada = self._registrar_tarefa(texto, interpretacao)
                    task_id = tarefa.task_id
                    resposta = (
                        self._executar_etapas_da_tarefa(
                            task_id,
                            perfil,
                            intents=list(interpretacao.actions)
                            if interpretacao.intent == "sequence"
                            else [interpretacao],
                        )
                        if criada
                        else tarefa.clarification or "Esse pedido já está em andamento; não vou repetir as etapas."
                    )
                self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                self.atualizar_estado("🔊 FALANDO")
                with self.tts_lock:
                    falar(resposta)
                return

            if interpretacao.reason in {"negation", "hypothetical_language"}:
                resposta = "Entendi, não vou executar essa ação."
                self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                return

            if interpretacao.intent in {"statement", "suggestion"}:
                resposta = (
                    "Entendi, vou levar essa preferência em conta nesta conversa."
                    if interpretacao.reason == "preference_or_habit"
                    else "Entendi. Se quiser que eu faça isso, é só pedir diretamente."
                )
                self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                return

            texto_execucao = (
                interpretacao.canonical_command
                if interpretacao.is_action and interpretacao.canonical_command
                else texto
            )

            if interpretacao.intent == "question":
                self.atualizar_estado("🧠 PENSANDO")
                resposta = self._perguntar_com_contexto(texto)
                self.root.after(0, lambda r=resposta: self.adicionar_mensagem("JARVIS", r))
                with self.tts_lock:
                    falar(resposta)
                return

            if perfil == "Público":
                resultado = (
                    executar_comando_publico(texto_execucao, intent=interpretacao)
                    if interpretacao.category == "file"
                    else executar_comando_publico(texto_execucao)
                )
                resposta = resultado if resultado else self._perguntar_com_contexto(texto)

                self.root.after(
                    0,
                    lambda r=resposta: self.adicionar_mensagem("JARVIS", r),
                )
                self.atualizar_estado("🔊 FALANDO")
                with self.tts_lock:
                    falar(resposta)
                return

            comando_aula = classificar_comando_aula(normalizar_texto(texto_execucao))

            if comando_aula == "iniciar":
                if self.gravacao_aula_thread is not None and self.gravacao_aula_thread.is_alive():
                    self.root.after(0, lambda: self.adicionar_mensagem("JARVIS", "A gravação da aula já está ativa."))
                    return

                self.root.after(0, lambda: self.adicionar_mensagem("JARVIS", "Gravação da aula iniciada. Diga 'parar gravação da aula' para encerrar."))
                self.gravacao_aula_stop = threading.Event()
                self.gravacao_aula_thread = threading.Thread(
                    target=gravar_aula_continua,
                    args=(r"C:\Users\User\Downloads\Assistente\aula_teams.wav", self.gravacao_aula_stop),
                    daemon=True,
                )
                self.gravacao_aula_thread.start()
                return

            if comando_aula == "parar":
                if self.gravacao_aula_thread is not None and self.gravacao_aula_thread.is_alive():
                    self.root.after(0, lambda: self.adicionar_mensagem("JARVIS", "Encerrando gravação da aula..."))
                    self.gravacao_aula_stop.set()
                    self.gravacao_aula_thread.join(timeout=15)
                    caminho = r"C:\Users\User\Downloads\Assistente\aula_teams.wav"
                    transcricao = transcrever(caminho)
                    resumo = self._perguntar_com_contexto(
                        "Você é um assistente acadêmico brasileiro. "
                        "Resuma esta aula em português do Brasil, em tópicos, conceitos e tarefas.\n\n"
                        f"TRANSCRIÇÃO:\n{transcricao}"
                    )
                    self.root.after(0, lambda r=resumo: self.adicionar_mensagem("JARVIS", r),)
                    with self.tts_lock:
                        falar(resumo)
                    self.gravacao_aula_thread = None
                    self.gravacao_aula_stop = None
                    return

                self.root.after(0, lambda: self.adicionar_mensagem("JARVIS", "Não há gravação da aula ativa."))
                return

            self.atualizar_estado("⚙️ EXECUTANDO")

            resultado = (
                executar_comando(texto_execucao, intent=interpretacao)
                if interpretacao.category == "file"
                else executar_comando(texto_execucao)
            )

            if resultado:
                if interpretacao.is_action:
                    with self.contexto_intencoes_lock:
                        self.contexto_intencoes.remember(interpretacao)
                logging.info("COMANDO | %s | RESULTADO | %s", texto, resultado)
                resposta = resultado
            else:
                logging.info("QWEN | %s", texto)
                self.atualizar_estado("🧠 PENSANDO")
                resposta = self._perguntar_com_contexto(texto)

            self.root.after(
                0,
                lambda r=resposta: self.adicionar_mensagem("JARVIS", r),
            )

            self.atualizar_estado("🔊 FALANDO")

            with self.tts_lock:
                falar(resposta)

        except Exception as erro:
            if task_id:
                tarefa = self.task_manager.get(task_id)
                if tarefa and tarefa.status not in {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}:
                    self.task_manager.fail(task_id, str(erro))
            mensagem = f"Erro ao processar comando:\n{erro}"
            self.root.after(0, lambda: self.adicionar_mensagem("JARVIS", mensagem))
            self.atualizar_estado("🔴 ERRO")
        finally:
            self.finalizar_tarefa()

    # ======================================================
    # VOZ
    # ======================================================

    def iniciar_voz(self):
        self.iniciar_tarefa()
        self.executor.submit(self.processar_voz)

    def processar_voz(self):
        perfil = self.perfil_atual
        try:
            self.atualizar_estado("🔴 OUVINDO")
            audio = gravar_audio()
            self.atualizar_estado("📝 TRANSCRIBINDO")

            texto = transcrever(audio)
            logging.info("VOZ | %s", texto)

            if not texto:
                self.finalizar_tarefa()
                return

            self.root.after(
                0,
                lambda t=texto: self.adicionar_mensagem("VOCÊ", t),
            )

            self.processar_texto(texto, perfil)

        except Exception as erro:
            mensagem = f"Erro no microfone:\n{erro}"
            self.root.after(0, lambda: self.adicionar_mensagem("JARVIS", mensagem))
            self.atualizar_estado("🔴 ERRO")
            self.finalizar_tarefa()

    # ======================================================
    # AULA DO TEAMS
    # ======================================================

    def iniciar_aula_teams(self):
        if self.perfil_atual == "Público":
            self.adicionar_mensagem("JARVIS", "Gravação de aula está bloqueada no perfil público.")
            return
        self.iniciar_tarefa()
        self.executor.submit(self.processar_aula_teams)

    def processar_aula_teams(self):
        try:
            self.atualizar_estado("🎧 GRAVANDO AULA")
            audio = gravar_aula_teams(tempo_maximo=600)
            self.atualizar_estado("📝 TRANSCRIBINDO AULA")

            texto = transcrever(audio)
            logging.info("AULA | %s", texto)

            if not texto:
                self.root.after(
                    0,
                    lambda: self.adicionar_mensagem("JARVIS", "Não consegui extrair áudio da aula."),
                )
                return

            self.root.after(
                0,
                lambda t=texto: self.adicionar_mensagem("VOCÊ", "Transcrição da aula:\n" + t[:5000]),
            )

            self.atualizar_estado("🧠 RESUMINDO AULA")

            prompt = (
                "Você é um assistente acadêmico brasileiro. "
                "Resuma esta aula em português do Brasil. "
                "Use estrutura clara: tema principal, tópicos, conceitos-chave, "
                "resumo em 5 itens e tarefas ou pendências. "
                "Se houver algo mal explicado ou incompleto, deixe explícito.\n\n"
                f"TRANSCRIÇÃO:\n{texto}"
            )

            resumo = self._perguntar_com_contexto(prompt)

            self.root.after(
                0,
                lambda r=resumo: self.adicionar_mensagem("JARVIS", r),
            )

            self.atualizar_estado("🔊 FALANDO")

            with self.tts_lock:
                falar(resumo)

        except Exception as erro:
            mensagem = f"Erro ao gravar e resumir a aula:\n{erro}"
            self.root.after(0, lambda: self.adicionar_mensagem("JARVIS", mensagem))
            self.atualizar_estado("🔴 ERRO")
        finally:
            self.finalizar_tarefa()

    # ======================================================
    # ANÁLISE DE PRINT
    # ======================================================

    def iniciar_analise_print(self):
        if self.perfil_atual == "Público":
            self.adicionar_mensagem("JARVIS", "Análise de tela está bloqueada no perfil público.")
            return
        self.iniciar_tarefa()
        self.executor.submit(self.processar_analise_print)

    def processar_analise_print(self):
        try:
            self.atualizar_estado("TIRANDO PRINT")
            tirar_print()
            self.atualizar_estado("ANALISANDO")

            ultimo_print = obter_ultimo_print()

            if ultimo_print is None:
                self.root.after(
                    0,
                    lambda: self.adicionar_mensagem("JARVIS", "Não encontrei o print para analisar."),
                )
                self.finalizar_tarefa()
                return

            resposta = analisar_imagem(
                ultimo_print,
                "Analise este print cuidadosamente e me diga o que aparece nele. "
                "Se houver erros, mensagens ou informações importantes, explique "
                "de forma clara e direta.",
            )

            self.root.after(
                0,
                lambda r=resposta: self.adicionar_mensagem("JARVIS", r),
            )
            self.atualizar_estado("FALANDO")

            with self.tts_lock:
                falar(resposta)

            self.finalizar_tarefa()

        except Exception as erro:
            mensagem = f"Erro ao analisar o print:\n{erro}"
            self.root.after(0, lambda: self.adicionar_mensagem("JARVIS", mensagem))
            self.finalizar_tarefa()

    # ======================================================
    # INICIAR
    # ======================================================

    def iniciar(self):
        self.root.mainloop()


# ==========================================================
# EXECUÇÃO
# ==========================================================

if __name__ == "__main__":
    interface = JarvisInterface()
    interface.iniciar()
