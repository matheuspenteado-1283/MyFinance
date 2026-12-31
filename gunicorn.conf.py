"""O gunicorn lê este arquivo sozinho, qualquer que seja o comando de arranque.

Um pedido à SID espera pelo agente vários segundos. Com um só fio por processo, dois pedidos ao mesmo tempo
parariam o app para todos.
"""
threads = 4
