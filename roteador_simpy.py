# -*- coding: utf-8 -*-
"""
DEC7523 Modelagem e Simulação - Trabalho 2
Modelo de simulação de um roteador em SimPy

Arquitetura baseada em Kurose & Ross (2021), cap. 4, "O que há dentro de um roteador?":

  Fonte 0 --> [Porta de entrada 0] --+                        +--> [Porta de saída 0] --> Destino 0
  Fonte 1 --> [Porta de entrada 1] --+--> [  Elemento de   ] --+--> [Porta de saída 1] --> Destino 1
  Fonte 2 --> [Porta de entrada 2] --+    [   comutação    ]   +--> [Porta de saída 2] --> Destino 2
                     ^
                     | cópia da tabela de encaminhamento
          [Processador de roteamento]   (plano de controle)

  Porta de entrada : terminação de linha -> processamento de enlace -> consulta à tabela
                     (maior prefixo correspondente) -> fila de entrada (buffer) -> comutação
  Comutação        : via memória | via barramento | via rede de interconexão (crossbar)
  Porta de saída   : fila de saída (buffer + política de descarte: drop-tail, RED ou
                     expulsão seletiva) -> escalonador de pacotes
                     (FIFO | prioridade | round robin | WFQ) -> enlace -> terminação de linha
  Proc. roteamento : mantém a tabela de roteamento e gera a tabela de encaminhamento

Uso rápido:
    pip install simpy
    python roteador_simpy.py                       # cenário padrão (carga média, rho = 0.7)
    python roteador_simpy.py --rho 0.3             # carga baixa
    python roteador_simpy.py --rho 1.2             # carga altíssima (sobrecarga)
    python roteador_simpy.py --buffer-saida 0      # buffer zero
    python roteador_simpy.py --buffer-saida inf    # buffer infinito
    python roteador_simpy.py --validar             # comparação com a fila M/M/1 teórica
    python roteador_simpy.py --help                # todas as opções
"""
from __future__ import annotations

import argparse
import ipaddress
import math
import random
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
from itertools import accumulate
from typing import Optional

import simpy

# Classes de tráfego
VOZ, DADOS = 0, 1
NOME_CLASSE = {VOZ: "voz", DADOS: "dados"}


# =============================================================================
# Parâmetros do modelo
# =============================================================================
@dataclass
class Config:
    # ---------------- Tráfego (3 fontes, uma por porta de entrada) ----------------
    n_portas: int = 3
    rho: float = 0.7                  # carga oferecida a cada porta de saída (tráfego uniforme)
    lam: Optional[float] = None       # taxa de chegada por fonte (pacotes/s); se definida, ignora rho
    matriz_trafego: Optional[list] = None  # P[i][j] = prob. de um pacote da fonte i ir ao destino j
    frac_voz: float = 0.20            # fração de pacotes de voz (sensíveis a atraso)
    tam_voz: int = 200                # bytes (ex.: 20 ms de G.711 + cabeçalhos RTP/UDP/IP)
    tam_dados: tuple = ((64, 0.50), (576, 0.20), (1500, 0.30))  # (bytes, probabilidade)
    dist_tamanho: str = "mix"         # "mix" (voz + dados) ou "exp" (exponencial, p/ validação M/M/1)
    tam_medio_exp: float = 500.0      # bytes, usado quando dist_tamanho = "exp"

    # ---------------- Portas ----------------
    taxa_enlace: float = 10e6         # bps de cada enlace de saída
    t_proc_entrada: float = 5e-6      # s por pacote: processamento de enlace + consulta à tabela
    buffer_entrada: Optional[int] = 64  # pacotes em espera na porta de entrada (None = infinito)
    buffer_saida: Optional[int] = 64    # pacotes em espera na porta de saída (None = infinito)

    # ---------------- Elemento de comutação ----------------
    comutacao: str = "barramento"     # "memoria", "barramento" ou "crossbar"
    taxa_comutacao: float = 30e6      # bps (memória: banda de acesso; barramento/crossbar: velocidade)

    # ---------------- Escalonamento e descarte na porta de saída ----------------
    escalonador: str = "FIFO"         # "FIFO", "PRIORIDADE", "RR" ou "WFQ"
    pesos_wfq: tuple = (3.0, 1.0)     # pesos (voz, dados) do WFQ
    descarte: str = "droptail"        # "droptail" ou "RED"
    expulsao_voz: bool = False        # descarte seletivo: com o buffer de saída cheio, um pacote de
                                      # voz que chega toma o lugar do último pacote de dados da fila
    red_min: float = 0.25             # limiar mínimo do RED (fração do buffer de saída)
    red_max: float = 0.75             # limiar máximo do RED (fração do buffer de saída)
    red_pmax: float = 0.10            # probabilidade máxima de descarte do RED
    red_w: float = 0.002              # peso da média móvel exponencial do RED

    # ---------------- Controle da simulação ----------------
    tempo_sim: float = 10.0           # s de tempo simulado
    aquecimento: float = 1.0          # s iniciais descartados (regime transitório)
    semente: int = 1


def tamanho_medio(cfg: Config) -> float:
    """Tamanho médio de pacote E[S] em bytes."""
    if cfg.dist_tamanho == "exp":
        return cfg.tam_medio_exp
    media_dados = sum(b * p for b, p in cfg.tam_dados)
    return cfg.frac_voz * cfg.tam_voz + (1 - cfg.frac_voz) * media_dados


def matriz(cfg: Config) -> list:
    if cfg.matriz_trafego is not None:
        return cfg.matriz_trafego
    n = cfg.n_portas
    return [[1.0 / n] * n for _ in range(n)]


def taxa_por_fonte(cfg: Config) -> float:
    """lambda de cada fonte (pacotes/s). Com tráfego uniforme, cada saída recebe
    lambda pacotes/s, logo rho = lambda * E[S] * 8 / C  =>  lambda = rho * C / (8 E[S])."""
    if cfg.lam is not None:
        return cfg.lam
    return cfg.rho * cfg.taxa_enlace / (8 * tamanho_medio(cfg))


def buffer_recomendado(rtt: float, capacidade: float, n_fluxos: int = 1,
                       tam_medio_bytes: float = 500.0):
    """Dimensionamento de buffer citado em Kurose & Ross:
    regra prática (RFC 3439): B = RTT * C
    para N fluxos TCP (Appenzeller et al., 2004): B = RTT * C / sqrt(N).
    Retorna (bits, pacotes)."""
    bits = rtt * capacidade / math.sqrt(n_fluxos)
    return bits, bits / (8 * tam_medio_bytes)


# =============================================================================
# Utilitários de estatística
# =============================================================================
class MediaTemporal:
    """Média ponderada no tempo de uma variável de estado (tamanho de fila, ocupação)."""

    def __init__(self, env, valor=0):
        self.env = env
        self.valor = valor
        self.t0 = self.t_ult = env.now
        self.area = 0.0
        self.maximo = valor

    def atualizar(self, valor):
        agora = self.env.now
        self.area += self.valor * (agora - self.t_ult)
        self.t_ult = agora
        self.valor = valor
        if valor > self.maximo:
            self.maximo = valor

    def reiniciar(self):
        self.area = 0.0
        self.t0 = self.t_ult = self.env.now
        self.maximo = self.valor

    def media(self):
        agora = self.env.now
        area = self.area + self.valor * (agora - self.t_ult)
        return area / (agora - self.t0) if agora > self.t0 else 0.0


def percentil(valores, p):
    if not valores:
        return float("nan")
    v = sorted(valores)
    k = (len(v) - 1) * p / 100.0
    i = int(k)
    j = min(i + 1, len(v) - 1)
    return v[i] + (v[j] - v[i]) * (k - i)


def media(valores):
    return sum(valores) / len(valores) if valores else float("nan")


def desvio(valores):
    if len(valores) < 2:
        return float("nan")
    m = media(valores)
    return math.sqrt(sum((x - m) ** 2 for x in valores) / (len(valores) - 1))


class Escolha:
    """Sorteio discreto rápido a partir de (valores, probabilidades)."""

    def __init__(self, valores, probs):
        self.valores = list(valores)
        total = sum(probs)
        self.acum = list(accumulate(p / total for p in probs))
        self.acum[-1] = 1.0

    def sortear(self, rng):
        return self.valores[bisect_right(self.acum, rng.random())]


# =============================================================================
# Pacote
# =============================================================================
class Pacote:
    __slots__ = ("id", "fonte", "classe", "tamanho", "ip_destino", "destino", "porta_saida",
                 "t_criacao", "t_ini_entrada", "t_comut", "t_chegada_saida", "t_ini_tx", "t_saida")

    def __init__(self, pid, fonte, classe, tamanho, ip_destino, destino, t):
        self.id = pid
        self.fonte = fonte
        self.classe = classe
        self.tamanho = tamanho          # bytes
        self.ip_destino = ip_destino    # endereço IPv4 de destino (inteiro)
        self.destino = destino          # rede de destino sorteada (para verificação)
        self.porta_saida = None         # definida pela consulta à tabela de encaminhamento
        self.t_criacao = t              # chegada à porta de entrada
        self.t_ini_entrada = None       # início do processamento na porta de entrada
        self.t_comut = None             # início da travessia do elemento de comutação
        self.t_chegada_saida = None     # chegada à porta de saída
        self.t_ini_tx = None            # início da transmissão no enlace de saída
        self.t_saida = None             # fim da transmissão


# =============================================================================
# Processador de roteamento (plano de controle)
# =============================================================================
class ProcessadorRoteamento:
    """Mantém a tabela de roteamento (aqui estática, configurada pelo administrador)
    e calcula a tabela de encaminhamento, cuja cópia é instalada em cada porta de entrada.
    Os prefixos seguem o exemplo de Kurose & Ross (seção 4.2.1), em que
    200.23.24.0/24 e 200.23.24.0/21 se sobrepõem e a regra do maior prefixo decide."""

    TABELA_ROTEAMENTO = [
        ("200.23.16.0/21", 0),
        ("200.23.24.0/24", 1),
        ("200.23.24.0/21", 2),
    ]

    # Faixas de endereços que cada destino recebe (cada faixa casa com a porta indicada)
    FAIXAS_DESTINO = {
        0: ("200.23.16.0", "200.23.23.255"),
        1: ("200.23.24.0", "200.23.24.255"),
        2: ("200.23.25.0", "200.23.31.255"),
    }

    def __init__(self):
        self.tabela_roteamento = list(self.TABELA_ROTEAMENTO)
        self.faixas = {d: (int(ipaddress.IPv4Address(a)), int(ipaddress.IPv4Address(b)))
                       for d, (a, b) in self.FAIXAS_DESTINO.items()}

    def gerar_tabela_encaminhamento(self):
        entradas = []
        for prefixo, porta in self.tabela_roteamento:
            rede = ipaddress.IPv4Network(prefixo)
            entradas.append((int(rede.network_address), int(rede.netmask), rede.prefixlen, porta))
        entradas.sort(key=lambda e: -e[2])   # maior prefixo primeiro
        return entradas


# =============================================================================
# Elemento de comutação
# =============================================================================
class ElementoComutacao:
    """Três tipos descritos em Kurose & Ross (seção 4.2.2):
    - memória   : o pacote é copiado para a memória e lido de volta (2 acessos); um por vez.
    - barramento: o pacote atravessa um barramento compartilhado; um pacote por vez.
    - crossbar  : rede de interconexão não bloqueante; pacotes para saídas diferentes
                  passam em paralelo, mas dois pacotes para a MESMA saída disputam a coluna
                  (gera bloqueio de cabeça de fila, HOL, na porta de entrada)."""

    def __init__(self, env, cfg: Config):
        self.env = env
        self.tipo = cfg.comutacao
        self.taxa = cfg.taxa_comutacao
        if self.tipo in ("memoria", "barramento"):
            self.recursos = [simpy.Resource(env, capacity=1)]
        elif self.tipo == "crossbar":
            self.recursos = [simpy.Resource(env, capacity=1) for _ in range(cfg.n_portas)]
        else:
            raise ValueError(f"tipo de comutação desconhecido: {self.tipo}")
        self.uso = [MediaTemporal(env) for _ in self.recursos]

    def tempo_transferencia(self, pkt: Pacote) -> float:
        bits = pkt.tamanho * 8
        if self.tipo == "memoria":
            return 2 * bits / self.taxa    # escrita + leitura na memória
        return bits / self.taxa

    def transferir(self, pkt: Pacote, porta_saida: int):
        """Processo (usado com 'yield from') que leva o pacote até a porta de saída."""
        k = porta_saida if self.tipo == "crossbar" else 0
        with self.recursos[k].request() as req:
            yield req
            pkt.t_comut = self.env.now
            self.uso[k].atualizar(1)
            yield self.env.timeout(self.tempo_transferencia(pkt))
            self.uso[k].atualizar(0)

    def utilizacao(self):
        return media([u.media() for u in self.uso])


# =============================================================================
# Escalonadores de pacotes (porta de saída)
# =============================================================================
class EscalonadorFIFO:
    """Primeiro a chegar, primeiro a ser servido."""

    def __init__(self):
        self.fila = deque()

    def __len__(self):
        return len(self.fila)

    def enfileirar(self, pkt):
        self.fila.append(pkt)

    def retirar(self):
        return self.fila.popleft()

    def remover_ultimo(self, classe):
        """Retira da fila o pacote mais recente da classe indicada (ou None)."""
        for i in range(len(self.fila) - 1, -1, -1):
            if self.fila[i].classe == classe:
                pkt = self.fila[i]
                del self.fila[i]
                return pkt
        return None

    def reiniciar(self):
        pass


class EscalonadorPorClasse:
    """Base para escalonadores com uma fila por classe (voz, dados)."""

    def __init__(self):
        self.filas = [deque(), deque()]
        self.n = 0

    def __len__(self):
        return self.n

    def enfileirar(self, pkt):
        self.filas[pkt.classe].append(pkt)
        self.n += 1

    def remover_ultimo(self, classe):
        if not self.filas[classe]:
            return None
        self.n -= 1
        item = self.filas[classe].pop()
        return item[1] if isinstance(item, tuple) else item

    def reiniciar(self):
        pass


class EscalonadorPrioridade(EscalonadorPorClasse):
    """Prioridade estrita não preemptiva: voz sempre antes de dados."""

    def retirar(self):
        for fila in self.filas:
            if fila:
                self.n -= 1
                return fila.popleft()
        raise IndexError("fila vazia")


class EscalonadorRR(EscalonadorPorClasse):
    """Round robin entre as classes (conservativo: não fica ocioso se há pacote)."""

    def __init__(self):
        super().__init__()
        self.proxima = 0

    def retirar(self):
        for k in range(2):
            c = (self.proxima + k) % 2
            if self.filas[c]:
                self.proxima = (c + 1) % 2
                self.n -= 1
                return self.filas[c].popleft()
        raise IndexError("fila vazia")


class EscalonadorWFQ(EscalonadorPorClasse):
    """Enfileiramento justo ponderado (WFQ), implementado pela aproximação
    Self-Clocked Fair Queueing: cada pacote recebe um rótulo de término
    F = max(F_anterior_da_classe, V) + tamanho / peso, e é servido o menor F."""

    def __init__(self, pesos):
        super().__init__()
        self.pesos = pesos
        self.ult_F = [0.0, 0.0]
        self.V = 0.0

    def enfileirar(self, pkt):
        c = pkt.classe
        F = max(self.ult_F[c], self.V) + pkt.tamanho / self.pesos[c]
        self.ult_F[c] = F
        self.filas[c].append((F, pkt))
        self.n += 1

    def retirar(self):
        candidatas = [c for c in (0, 1) if self.filas[c]]
        c = min(candidatas, key=lambda c: self.filas[c][0][0])
        F, pkt = self.filas[c].popleft()
        self.V = F
        self.n -= 1
        return pkt

    def reiniciar(self):
        # chamado quando a porta fica ociosa: começa novo período ocupado
        self.V = 0.0
        self.ult_F = [0.0, 0.0]


def criar_escalonador(cfg: Config):
    nome = cfg.escalonador.upper()
    if nome == "FIFO":
        return EscalonadorFIFO()
    if nome == "PRIORIDADE":
        return EscalonadorPrioridade()
    if nome == "RR":
        return EscalonadorRR()
    if nome == "WFQ":
        return EscalonadorWFQ(cfg.pesos_wfq)
    raise ValueError(f"escalonador desconhecido: {cfg.escalonador}")


# =============================================================================
# Porta de entrada
# =============================================================================
class PortaEntrada:
    """Terminação de linha + processamento de enlace + consulta à tabela (LPM)
    + fila de entrada. Serve os pacotes em ordem FIFO; enquanto o pacote da cabeça
    espera pelo elemento de comutação, os demais aguardam (bloqueio HOL)."""

    def __init__(self, env, idx, roteador):
        self.env = env
        self.idx = idx
        self.rot = roteador
        self.cfg = roteador.cfg
        self.tabela = roteador.proc_roteamento.gerar_tabela_encaminhamento()  # cópia local
        self.fila = deque()
        self.atual = None            # pacote em processamento / aguardando a comutação
        self._acordar = None
        self.ocupacao = MediaTemporal(env)
        env.process(self.executar())

    def consultar(self, ip: int):
        """Consulta à tabela de encaminhamento pela regra do maior prefixo correspondente."""
        for rede, mascara, _, porta in self.tabela:
            if ip & mascara == rede:
                return porta
        return None

    def receber(self, pkt: Pacote):
        """Terminação de linha: o pacote chega pelo enlace de entrada."""
        if self.atual is None and not self.fila:
            self.atual = pkt
            self._despertar()
            return
        B = self.cfg.buffer_entrada
        if B is not None and len(self.fila) >= B:
            self.rot.coletor.descartado(pkt, "entrada")
            return
        self.fila.append(pkt)
        self.ocupacao.atualizar(len(self.fila))

    def _despertar(self):
        if self._acordar is not None and not self._acordar.triggered:
            self._acordar.succeed()

    def executar(self):
        env, cfg = self.env, self.cfg
        while True:
            if self.atual is None and not self.fila:
                self._acordar = env.event()
                yield self._acordar
                self._acordar = None
            if self.atual is None:
                self.atual = self.fila.popleft()
                self.ocupacao.atualizar(len(self.fila))
            pkt = self.atual
            pkt.t_ini_entrada = env.now
            # processamento de enlace (desencapsulamento) + consulta à tabela
            yield env.timeout(cfg.t_proc_entrada)
            porta = self.consultar(pkt.ip_destino)
            pkt.porta_saida = porta
            if porta is None:
                self.rot.coletor.descartado(pkt, "sem_rota")
                self.atual = None
                continue
            # travessia do elemento de comutação (espera pela comutação = bloqueio HOL)
            yield from self.rot.comutacao.transferir(pkt, porta)
            self.atual = None
            self.rot.saidas[porta].receber(pkt)


# =============================================================================
# Porta de saída
# =============================================================================
class PortaSaida:
    """Fila de saída (buffer finito ou infinito) + política de descarte
    (drop-tail ou RED) + escalonador + transmissão no enlace de saída."""

    def __init__(self, env, idx, roteador, rng):
        self.env = env
        self.idx = idx
        self.rot = roteador
        self.cfg = roteador.cfg
        self.rng = rng
        self.esc = criar_escalonador(self.cfg)
        self.atual = None            # pacote em transmissão
        self._acordar = None
        self.ocupacao = MediaTemporal(env)
        self.ocupado = MediaTemporal(env)   # 1 enquanto transmite: utilização do enlace
        self.red_media = 0.0
        env.process(self.executar())

    def descartar(self) -> bool:
        cfg = self.cfg
        B = cfg.buffer_saida
        q = len(self.esc)
        if B is not None and q >= B:
            return True                       # buffer cheio: descarte no final da fila
        if cfg.descarte.upper() == "RED" and B:
            self.red_media = (1 - cfg.red_w) * self.red_media + cfg.red_w * q
            lo, hi = cfg.red_min * B, cfg.red_max * B
            if self.red_media >= hi:
                return True
            if self.red_media > lo:
                p = cfg.red_pmax * (self.red_media - lo) / (hi - lo)
                return self.rng.random() < p
        return False

    def receber(self, pkt: Pacote):
        pkt.t_chegada_saida = self.env.now
        if self.atual is None and len(self.esc) == 0:
            self.esc.reiniciar()
            self.atual = pkt
            self._despertar()
            return
        B = self.cfg.buffer_saida
        if (self.cfg.expulsao_voz and pkt.classe == VOZ and B is not None
                and len(self.esc) >= B):
            # descarte seletivo: a voz expulsa o pacote de dados mais recente da fila
            vitima = self.esc.remover_ultimo(DADOS)
            if vitima is not None:
                self.rot.coletor.descartado(vitima, "saida")
                self.esc.enfileirar(pkt)
                self.ocupacao.atualizar(len(self.esc))
                return
        if self.descartar():
            self.rot.coletor.descartado(pkt, "saida")
            return
        self.esc.enfileirar(pkt)
        self.ocupacao.atualizar(len(self.esc))

    def _despertar(self):
        if self._acordar is not None and not self._acordar.triggered:
            self._acordar.succeed()

    def executar(self):
        env, cfg = self.env, self.cfg
        while True:
            if self.atual is None and len(self.esc) == 0:
                self._acordar = env.event()
                yield self._acordar
                self._acordar = None
            if self.atual is None:
                self.atual = self.esc.retirar()       # escalonador escolhe o próximo
                self.ocupacao.atualizar(len(self.esc))
            pkt = self.atual
            pkt.t_ini_tx = env.now
            self.ocupado.atualizar(1)
            # processamento de enlace (encapsulamento) + transmissão na linha
            yield env.timeout(pkt.tamanho * 8 / cfg.taxa_enlace)
            self.ocupado.atualizar(0)
            pkt.t_saida = env.now
            self.atual = None
            self.rot.coletor.entregue(pkt)


# =============================================================================
# Coleta de estatísticas
# =============================================================================
class Coletor:
    def __init__(self, env, cfg: Config):
        self.env = env
        self.aq = cfg.aquecimento
        n = cfg.n_portas
        self.gerados = [0, 0]
        self.entregues = [0, 0]
        self.desc = {"entrada": [0, 0], "saida": [0, 0], "sem_rota": [0, 0]}
        self.atrasos = [[], []]                 # atraso total por classe (s)
        self.esp_entrada, self.esp_comut, self.esp_saida = [], [], []
        self.bits_saida = [0] * n
        self.erros_lpm = 0
        self.proc_entrada = cfg.t_proc_entrada

    def gerado(self, pkt):
        if pkt.t_criacao >= self.aq:
            self.gerados[pkt.classe] += 1

    def descartado(self, pkt, local):
        if pkt.t_criacao >= self.aq:
            self.desc[local][pkt.classe] += 1

    def entregue(self, pkt):
        if self.env.now >= self.aq:
            self.bits_saida[pkt.porta_saida] += pkt.tamanho * 8
        if pkt.porta_saida != pkt.destino:
            self.erros_lpm += 1
        if pkt.t_criacao < self.aq:
            return
        c = pkt.classe
        self.entregues[c] += 1
        self.atrasos[c].append(pkt.t_saida - pkt.t_criacao)
        self.esp_entrada.append(pkt.t_ini_entrada - pkt.t_criacao)
        self.esp_comut.append(pkt.t_comut - pkt.t_ini_entrada - self.proc_entrada)
        self.esp_saida.append(pkt.t_ini_tx - pkt.t_chegada_saida)


# =============================================================================
# Roteador
# =============================================================================
class Roteador:
    def __init__(self, env, cfg: Config, rng_red):
        if cfg.n_portas != 3:
            raise ValueError("a tabela de encaminhamento do modelo foi definida para 3 portas")
        self.env = env
        self.cfg = cfg
        self.coletor = Coletor(env, cfg)
        self.proc_roteamento = ProcessadorRoteamento()
        self.comutacao = ElementoComutacao(env, cfg)
        self.entradas = [PortaEntrada(env, i, self) for i in range(cfg.n_portas)]
        self.saidas = [PortaSaida(env, j, self, rng_red) for j in range(cfg.n_portas)]


# =============================================================================
# Fontes de tráfego
# =============================================================================
def fonte(env, i, cfg: Config, roteador: Roteador, rng: random.Random, lam: float):
    """Fonte i: chegadas de Poisson (intervalos exponenciais) na porta de entrada i."""
    escolha_destino = Escolha(range(cfg.n_portas), matriz(cfg)[i])
    escolha_dados = Escolha([b for b, _ in cfg.tam_dados], [p for _, p in cfg.tam_dados])
    faixas = roteador.proc_roteamento.faixas
    pid = 0
    while True:
        yield env.timeout(rng.expovariate(lam))
        if cfg.dist_tamanho == "exp":
            classe, tam = DADOS, rng.expovariate(1.0 / cfg.tam_medio_exp)
        elif rng.random() < cfg.frac_voz:
            classe, tam = VOZ, cfg.tam_voz
        else:
            classe, tam = DADOS, escolha_dados.sortear(rng)
        destino = escolha_destino.sortear(rng)
        ip = rng.randint(*faixas[destino])
        pkt = Pacote(pid, i, classe, tam, ip, destino, env.now)
        pid += 1
        roteador.coletor.gerado(pkt)
        roteador.entradas[i].receber(pkt)


# =============================================================================
# Execução de uma replicação
# =============================================================================
def simular(cfg: Config) -> dict:
    """Executa uma replicação e devolve um dicionário com as métricas."""
    env = simpy.Environment()
    rng_red = random.Random(cfg.semente * 7919 + 99)
    rot = Roteador(env, cfg, rng_red)
    lam = taxa_por_fonte(cfg)
    for i in range(cfg.n_portas):
        # um fluxo de números aleatórios por fonte (permite números aleatórios comuns
        # entre cenários com a mesma semente)
        env.process(fonte(env, i, cfg, rot, random.Random(cfg.semente * 1000 + i), lam))

    def aquecimento():
        yield env.timeout(cfg.aquecimento)
        for p in rot.entradas:
            p.ocupacao.reiniciar()
        for p in rot.saidas:
            p.ocupacao.reiniciar()
            p.ocupado.reiniciar()
        for u in rot.comutacao.uso:
            u.reiniciar()

    env.process(aquecimento())
    env.run(until=cfg.tempo_sim)
    return resultados(cfg, rot, lam)


def resultados(cfg: Config, rot: Roteador, lam: float) -> dict:
    col = rot.coletor
    T = cfg.tempo_sim - cfg.aquecimento
    ms = 1000.0
    gerados = sum(col.gerados)
    entregues = sum(col.entregues)
    desc_ent = sum(col.desc["entrada"])
    desc_sai = sum(col.desc["saida"])
    desc_rota = sum(col.desc["sem_rota"])
    descartados = desc_ent + desc_sai + desc_rota
    em_transito = gerados - entregues - descartados
    todos = col.atrasos[VOZ] + col.atrasos[DADOS]

    def perda(c):
        g = col.gerados[c]
        d = col.desc["entrada"][c] + col.desc["saida"][c] + col.desc["sem_rota"][c]
        return 100.0 * d / g if g else float("nan")

    P = matriz(cfg)
    S = tamanho_medio(cfg)
    carga_saida = [sum(lam * P[i][j] for i in range(cfg.n_portas)) * 8 * S / cfg.taxa_enlace
                   for j in range(cfg.n_portas)]

    return {
        "lambda_fonte_pps": lam,
        "carga_oferecida_saida": carga_saida,
        "gerados": gerados,
        "entregues": entregues,
        "desc_entrada": desc_ent,
        "desc_saida": desc_sai,
        "desc_sem_rota": desc_rota,
        "em_transito": em_transito,
        "perda_pct": 100.0 * descartados / gerados if gerados else float("nan"),
        "perda_voz_pct": perda(VOZ),
        "perda_dados_pct": perda(DADOS),
        "atraso_medio_ms": media(todos) * ms,
        "atraso_p95_ms": percentil(todos, 95) * ms,
        "atraso_max_ms": (max(todos) if todos else float("nan")) * ms,
        "atraso_voz_medio_ms": media(col.atrasos[VOZ]) * ms,
        "atraso_voz_p95_ms": percentil(col.atrasos[VOZ], 95) * ms,
        "jitter_voz_ms": desvio(col.atrasos[VOZ]) * ms,
        "atraso_dados_medio_ms": media(col.atrasos[DADOS]) * ms,
        "espera_entrada_ms": media(col.esp_entrada) * ms,
        "espera_comutacao_ms": media(col.esp_comut) * ms,
        "espera_saida_ms": media(col.esp_saida) * ms,
        "vazao_total_mbps": sum(col.bits_saida) / T / 1e6,
        "vazao_saida_mbps": [b / T / 1e6 for b in col.bits_saida],
        "util_saida": [p.ocupado.media() for p in rot.saidas],
        "util_comutacao": rot.comutacao.utilizacao(),
        "fila_media_entrada": media([p.ocupacao.media() for p in rot.entradas]),
        "fila_max_entrada": max(p.ocupacao.maximo for p in rot.entradas),
        "fila_media_saida": media([p.ocupacao.media() for p in rot.saidas]),
        "fila_max_saida": max(p.ocupacao.maximo for p in rot.saidas),
        "erros_lpm": col.erros_lpm,
    }


# =============================================================================
# Relatório em texto
# =============================================================================
def fmt_buffer(b):
    return "infinito" if b is None else f"{b} pacotes"


def relatorio(cfg: Config, r: dict) -> str:
    S = tamanho_medio(cfg)
    linhas = []
    add = linhas.append
    add("=" * 72)
    add("SIMULAÇÃO DE ROTEADOR - 3 entradas x 3 saídas (SimPy)")
    add("=" * 72)
    add("Configuração")
    add(f"  Carga oferecida por saída (rho) : {', '.join(f'{x:.2f}' for x in r['carga_oferecida_saida'])}")
    add(f"  Taxa de chegada por fonte       : {r['lambda_fonte_pps']:.1f} pacotes/s (Poisson)")
    add(f"  Tamanho médio de pacote         : {S:.1f} bytes ({cfg.dist_tamanho})")
    add(f"  Enlaces de saída                : {cfg.taxa_enlace / 1e6:.1f} Mbps")
    add(f"  Elemento de comutação           : {cfg.comutacao} a {cfg.taxa_comutacao / 1e6:.1f} Mbps")
    add(f"  Buffer entrada / saída          : {fmt_buffer(cfg.buffer_entrada)} / {fmt_buffer(cfg.buffer_saida)}")
    _, b1 = buffer_recomendado(0.250, cfg.taxa_enlace, 1, S)
    _, b100 = buffer_recomendado(0.250, cfg.taxa_enlace, 100, S)
    add(f"  Ref. Kurose (RTT = 250 ms)      : RTT*C = {b1:.0f} pacotes; RTT*C/sqrt(100 fluxos) = {b100:.0f} pacotes")
    add(f"  Escalonador / descarte          : {cfg.escalonador} / {cfg.descarte}"
        f"{' + expulsão de dados pela voz' if cfg.expulsao_voz else ''}")
    add(f"  Tempo simulado (aquecimento)    : {cfg.tempo_sim:.1f} s ({cfg.aquecimento:.1f} s)  semente={cfg.semente}")
    add("-" * 72)
    add("Pacotes (após o aquecimento)")
    add(f"  Gerados                         : {r['gerados']}")
    add(f"  Entregues                       : {r['entregues']}")
    add(f"  Descartados na entrada          : {r['desc_entrada']}")
    add(f"  Descartados na saída            : {r['desc_saida']}")
    add(f"  Ainda no roteador ao final      : {r['em_transito']}")
    add(f"  Taxa de perda (total/voz/dados) : {r['perda_pct']:.3f}% / {r['perda_voz_pct']:.3f}% / {r['perda_dados_pct']:.3f}%")
    add("-" * 72)
    add("Atraso no roteador")
    add(f"  Médio / p95 / máximo            : {r['atraso_medio_ms']:.3f} / {r['atraso_p95_ms']:.3f} / {r['atraso_max_ms']:.3f} ms")
    add(f"  Voz: médio / p95 / desvio       : {r['atraso_voz_medio_ms']:.3f} / {r['atraso_voz_p95_ms']:.3f} / {r['jitter_voz_ms']:.3f} ms")
    add(f"  Dados: médio                    : {r['atraso_dados_medio_ms']:.3f} ms")
    add(f"  Espera fila entrada / comutação / fila saída : "
        f"{r['espera_entrada_ms']:.3f} / {r['espera_comutacao_ms']:.3f} / {r['espera_saida_ms']:.3f} ms")
    add("-" * 72)
    add("Recursos")
    add(f"  Vazão total                     : {r['vazao_total_mbps']:.3f} Mbps")
    add(f"  Vazão por saída                 : {', '.join(f'{x:.3f}' for x in r['vazao_saida_mbps'])} Mbps")
    add(f"  Utilização dos enlaces de saída : {', '.join(f'{x:.3f}' for x in r['util_saida'])}")
    add(f"  Utilização da comutação         : {r['util_comutacao']:.3f}")
    add(f"  Fila média / máx. (entrada)     : {r['fila_media_entrada']:.3f} / {r['fila_max_entrada']} pacotes")
    add(f"  Fila média / máx. (saída)       : {r['fila_media_saida']:.3f} / {r['fila_max_saida']} pacotes")
    add(f"  Erros de encaminhamento (LPM)   : {r['erros_lpm']}")
    add("=" * 72)
    return "\n".join(linhas)


# =============================================================================
# Validação: comparação com a fila M/M/1
# =============================================================================
def validar(tempo=60.0, replicacoes=5):
    """Com comutação praticamente instantânea, processamento de entrada nulo,
    buffers infinitos e tamanhos exponenciais, cada porta de saída é uma fila M/M/1
    (a soma de fluxos de Poisson é Poisson). Compara simulação x teoria:
      W = 1/(mu - lambda)   e   Lq = rho^2 / (1 - rho)."""
    print("Validação do modelo contra a fila M/M/1 (porta de saída)")
    print(f"{'rho':>5} {'W teórico (ms)':>15} {'W simulado (ms)':>16} {'erro %':>8} "
          f"{'Lq teórico':>11} {'Lq simulado':>12}")
    for rho in (0.3, 0.5, 0.7, 0.9):
        Ws, Lqs = [], []
        for rep in range(replicacoes):
            cfg = Config(rho=rho, dist_tamanho="exp", t_proc_entrada=0.0,
                         comutacao="crossbar", taxa_comutacao=1e15,
                         buffer_entrada=None, buffer_saida=None,
                         tempo_sim=tempo, aquecimento=5.0, semente=100 + rep)
            r = simular(cfg)
            Ws.append(r["atraso_medio_ms"])
            Lqs.append(r["fila_media_saida"])
        mu = cfg.taxa_enlace / (8 * cfg.tam_medio_exp)
        lam = rho * mu
        W = 1000.0 / (mu - lam)
        Lq = rho ** 2 / (1 - rho)
        Wm, Lqm = media(Ws), media(Lqs)
        print(f"{rho:5.2f} {W:15.4f} {Wm:16.4f} {100 * (Wm - W) / W:8.2f} {Lq:11.4f} {Lqm:12.4f}")


# =============================================================================
# Linha de comando
# =============================================================================
def _buffer(txt):
    return None if txt.lower() in ("inf", "infinito", "none") else int(txt)


def main():
    p = argparse.ArgumentParser(description="Simulação de roteador 3x3 em SimPy")
    p.add_argument("--rho", type=float, help="carga oferecida por porta de saída (ex.: 0.3, 0.7, 1.2)")
    p.add_argument("--lam", type=float, help="taxa de chegada por fonte (pacotes/s); ignora --rho")
    p.add_argument("--comutacao", choices=["memoria", "barramento", "crossbar"])
    p.add_argument("--taxa-comutacao", type=float, help="Mbps")
    p.add_argument("--taxa-enlace", type=float, help="Mbps")
    p.add_argument("--escalonador", choices=["FIFO", "PRIORIDADE", "RR", "WFQ"])
    p.add_argument("--descarte", choices=["droptail", "RED"])
    p.add_argument("--expulsao-voz", action="store_true",
                   help="com o buffer de saída cheio, a voz expulsa o último pacote de dados")
    p.add_argument("--buffer-entrada", type=_buffer, default=argparse.SUPPRESS, help="pacotes ou 'inf'")
    p.add_argument("--buffer-saida", type=_buffer, default=argparse.SUPPRESS, help="pacotes ou 'inf'")
    p.add_argument("--tempo", type=float, help="tempo simulado (s)")
    p.add_argument("--aquecimento", type=float, help="período de aquecimento (s)")
    p.add_argument("--semente", type=int)
    p.add_argument("--saida", help="grava o relatório neste arquivo .txt")
    p.add_argument("--validar", action="store_true", help="compara o modelo com a fila M/M/1")
    a = p.parse_args()

    if a.validar:
        validar()
        return

    cfg = Config()
    mapa = {"rho": "rho", "lam": "lam", "comutacao": "comutacao", "escalonador": "escalonador",
            "descarte": "descarte", "tempo": "tempo_sim", "aquecimento": "aquecimento",
            "semente": "semente"}
    for arg, campo in mapa.items():
        v = getattr(a, arg)
        if v is not None:
            setattr(cfg, campo, v)
    if a.expulsao_voz:
        cfg.expulsao_voz = True
    if a.taxa_comutacao is not None:
        cfg.taxa_comutacao = a.taxa_comutacao * 1e6
    if a.taxa_enlace is not None:
        cfg.taxa_enlace = a.taxa_enlace * 1e6
    # buffers: só existem em 'a' se foram informados (None significa infinito)
    if hasattr(a, "buffer_entrada"):
        cfg.buffer_entrada = a.buffer_entrada
    if hasattr(a, "buffer_saida"):
        cfg.buffer_saida = a.buffer_saida

    r = simular(cfg)
    txt = relatorio(cfg, r)
    print(txt)
    if a.saida:
        with open(a.saida, "w", encoding="utf-8") as f:
            f.write(txt + "\n")


if __name__ == "__main__":
    main()
