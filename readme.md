# Simulação de um roteador IP em SimPy

Trabalho 2 da disciplina **DEC7523 – Modelagem e Simulação** (Engenharia de Computação, UFSC, 2026/2).

Modelo de simulação a eventos discretos de um roteador com **3 portas de entrada e 3 de saída**, construído com a biblioteca [SimPy](https://simpy.readthedocs.io) a partir da arquitetura descrita por Kurose e Ross em *Redes de Computadores e a Internet: Uma Abordagem Top-Down*. O trabalho avalia o roteador sob diferentes cargas e tamanhos de buffer e propõe uma melhoria, confirmada por novos testes.

## Componentes modelados

| Componente | No modelo |
|---|---|
| Fontes | 3 processos com chegadas de Poisson; 20% voz (200 B) e 80% dados (64, 576 e 1500 B) |
| Porta de entrada | terminação de linha, processamento de enlace, consulta à tabela pelo maior prefixo (LPM) e fila de entrada (bloqueio HOL) |
| Elemento de comutação | memória, barramento ou crossbar |
| Porta de saída | buffer, política de descarte (drop-tail, RED ou seletivo) e escalonador (FIFO, prioridade, round robin ou WFQ) |
| Processador de roteamento | gera a tabela de encaminhamento e instala uma cópia em cada porta de entrada |

## Estrutura do repositório

```
├── roteador_simpy.py          # modelo do roteador
├── experimentos.py            # experimentos com 10 replicações, arquivos TXT e gráficos
├── resultados/                # resultados gerados (resumos, replicações e gráficos)
└── Relatorio/                 # relatório no modelo de artigo da SBC (LaTeX)
    ├── main.tex
    ├── main.pdf
    ├── referencias.bib
    ├── fig_arquitetura.png
    └── diagrama_arquitetura.py  # gera a figura da arquitetura
```

## Requisitos

- Python 3.9 ou mais novo
- SimPy e matplotlib:

```
python -m pip install simpy matplotlib
```

## Como rodar

Execução de um cenário (padrão: carga média, ρ = 0,7):

```
python roteador_simpy.py
python roteador_simpy.py --rho 1.2 --buffer-saida inf
python roteador_simpy.py --comutacao crossbar --escalonador PRIORIDADE --expulsao-voz
python roteador_simpy.py --help
```

Validação contra a fila M/M/1 (cerca de 1 minuto):

```
python roteador_simpy.py --validar
```

Todos os experimentos (320 simulações; grava tudo em `resultados/`):

```
python experimentos.py --paralelo
python experimentos.py carga       # só o experimento 1
python experimentos.py buffer      # só o experimento 2
python experimentos.py melhoria    # só o experimento 3
```

Os resultados são reprodutíveis: cada replicação usa uma semente fixa.

## Experimentos

| Experimento | O que varia | Cenários |
|---|---|---|
| 1. Carga | ρ = 0,30 (baixa), 0,70 (média), 0,95 (alta) e 1,20 (altíssima) | 4 × 10 replicações |
| 2. Buffer | 0, 8, 32, 64, 256 pacotes e infinito, com ρ = 0,95 e 1,20 | 12 × 10 replicações |
| 3. Melhoria | original, + crossbar, + prioridade, + descarte seletivo | 16 × 10 replicações |

Cada replicação simula 10 s, com 1 s de aquecimento descartado. Os resumos trazem a média e o intervalo de confiança de 95%.

## Principais resultados

- **Validação:** o modelo difere da fila M/M/1 teórica em menos de 0,3%.
- **Carga:** o atraso médio cresce de 0,87 ms (ρ = 0,3) para 39 ms (ρ = 1,2). Em sobrecarga, o barramento satura e 16,6% dos pacotes são descartados já na entrada.
- **Buffer:** sem buffer, a perda passa de 60%. Com buffer infinito em sobrecarga, nada é descartado, mas a fila cresce sem limite e o atraso da voz (p95) passa de 1,6 s. Buffers de 32 a 64 pacotes foram o melhor compromisso.
- **Melhoria (crossbar + prioridade para voz + descarte seletivo):** em sobrecarga, o atraso médio da voz caiu de 38,8 ms para 1,1 ms e a perda de voz, de 18,2% para 0%. O roteador passou a entregar toda a capacidade de saída (30 Mbps). O custo é uma perda maior de pacotes de dados quando há sobrecarga.

Detalhes, tabelas e discussão estão em [`Relatorio/main.pdf`](Relatorio/main.pdf).

## Relatório

O relatório segue o modelo de artigo da SBC. Para compilar, dentro de `Relatorio/`:

```
latexmk -pdf main.tex
```

As figuras dos resultados são lidas diretamente da pasta `resultados/`.

## Autores

- Integrante 1
- Integrante 2
- Integrante 3