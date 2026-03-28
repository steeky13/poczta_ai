import time
import datetime
import logging
import os
import sys
import requests
import imaplib
import smtplib
import email
import json
from email.header import decode_header
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

# --- KONFIGURACJA ---
LOG_FILE = "agent_activity.log"
INTERVAL = 30 # Czas między sprawdzaniem poczty (sekundy)

# Discord Webhook
DISCORD_WEBHOOK_URL = "webhook"

# Hostinger Mail (IMAP/SMTP)
EMAIL_USER = "mail"
EMAIL_PASS = "haslomail"
IMAP_SERVER = "imap.hostinger.com"
SMTP_SERVER = "smtp.hostinger.com"
SMTP_PORT = 465

# Ollama (Lokalny/Zdalny serwer)
OLLAMA_URL = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "qwen3.5:9b"

# Statystyki i Pamięć
TOKEN_PRICE_PER_MILLION = 0.20  # USD za 1 milion tokenów
CONVERSATION_MEMORY = {}        # Słownik przechowujący historię konwersacji: {email: [historia]}
MAX_MEMORY_LEN = 6              # Ile ostatnich wiadomości w historii (3 pytania + 3 odpowiedzi)

# Konfiguracja logowania
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler(LOG_FILE, encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)

def report_to_discord(status_emoji, event_name, details, stats=None):
    """Wysyła estetyczny raport na kanał Discord (Discord Webhook)"""
    if not DISCORD_WEBHOOK_URL:
        return

    fields = []
    if stats:
        fields = [
            {"name": "🧠 Zużyte tokeny", "value": f"{stats['tokens']:,}".replace(',', ' '), "inline": True},
            {"name": "💰 Koszt (USD)", "value": f"${stats['cost']:.6f}", "inline": True},
            {"name": "📚 Długość pamięci", "value": f"{stats['memory_len']} wiadomości", "inline": True}
        ]

    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    embed = {
        "title": f"{status_emoji} {event_name}",
        "description": details,
        "color": 3447003 if status_emoji != "❌" and status_emoji != "⚠️" else 15158332,
        "fields": fields,
        "footer": {"text": f"Agent AI CEO | Zasilane przez Ollama ({OLLAMA_MODEL}) | {now}"}
    }
    
    payload = {"embeds": [embed]}
    try:
        requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=10)
    except Exception as e:
        logging.error(f"Błąd raportowania Discord: {e}")

def ask_ollama(email_addr, user_prompt, retries=3):
    """Wysyła zapytanie do modelu AI, dołączając kontekst i zliczając koszty."""
    
    # 1. Osobowość CEO
    system_prompt = (
        "Jesteś CEO innowacyjnej firmy technologicznej CyberSSL, która zajmuje się zaawansowanymi rozwiązaniami IT, cyberbezpieczeństwem oraz agentami AI. "
        "Twoje odpowiedzi muszą być profesjonalne, kulturalne, ale też konkretne, decyzyjne i wizjonerskie. "
        "Zwracaj się do klienta z szacunkiem. Skupiaj się na dostarczaniu rozwiązań i budowaniu wartości biznesowej. "
        "Odpowiadaj po polsku. Jeśli zapytanie jest nieetyczne, nielegalne lub niezgodne z polityką firmy, stanowczo odmawiaj, chroniąc reputację firmy."
    )
    
    # 2. Pobieranie i formatowanie pamięci konwersacji
    history = CONVERSATION_MEMORY.get(email_addr, [])
    
    if history:
        context = "Poprzednie wiadomości z tym klientem:\n" + "\n".join(history)
    else:
        context = "To jest pierwsza wiadomość od tego klienta."
        
    full_prompt = f"{system_prompt}\n\n{context}\n\nNowa wiadomość od klienta:\n{user_prompt}\n\nNapisz profesjonalną odpowiedź e-mail jako CEO (bez bloków kodu i markdown, czysty tekst):"
    
    # 3. Komunikacja z API Ollama
    for attempt in range(retries):
        try:
            payload = {
                "model": OLLAMA_MODEL,
                "prompt": full_prompt,
                "stream": False,
                "options": {
                    "temperature": 0.7
                }
            }
            
            logging.info(f"Oczekiwanie na odpowiedź AI (próba {attempt+1})...")
            response = requests.post(OLLAMA_URL, json=payload, timeout=120)
            
            if response.status_code == 200:
                data = response.json()
                ai_text = data.get("response", "").strip()
                
                # 4. Obliczanie statystyk i kosztów
                prompt_tokens = data.get("prompt_eval_count", 0)
                completion_tokens = data.get("eval_count", 0)
                total_tokens = prompt_tokens + completion_tokens
                cost = (total_tokens / 1_000_000) * TOKEN_PRICE_PER_MILLION
                
                if ai_text:
                    # 5. Aktualizacja pamięci
                    history.append(f"Klient: {user_prompt.strip()}")
                    history.append(f"CEO: {ai_text}")
                    # Zachowaj tylko ostatnie MAX_MEMORY_LEN wpisów
                    CONVERSATION_MEMORY[email_addr] = history[-MAX_MEMORY_LEN:]
                    
                    stats = {
                        "tokens": total_tokens, 
                        "cost": cost, 
                        "memory_len": len(CONVERSATION_MEMORY[email_addr]) // 2
                    }
                    return ai_text, stats
            else:
                logging.error(f"Błąd API Ollama HTTP {response.status_code}: {response.text}")
                
        except Exception as e:
            logging.error(f"Błąd komunikacji z Ollama (Próba {attempt+1}): {e}")
            
        time.sleep(3)
        
    return None, None

def send_reply(to_email, original_subject, body):
    """Wysyła odpowiedź e-mail przez serwer SMTP Hostinger."""
    try:
        msg = MIMEMultipart()
        msg['From'] = EMAIL_USER
        msg['To'] = to_email
        # Zabezpieczenie przed dublowaniem "Re: Re:"
        subject_prefix = "" if original_subject.lower().startswith("re:") else "Re: "
        msg['Subject'] = f"{subject_prefix}{original_subject}"
        
        # Stopka CEO
        signature = "\n\n--\nZ poważaniem,\nCEO Agent AI\nCyberSSL Technology"
        full_body = body + signature
        
        msg.attach(MIMEText(full_body, 'plain', 'utf-8'))
        
        with smtplib.SMTP_SSL(SMTP_SERVER, SMTP_PORT) as server:
            server.login(EMAIL_USER, EMAIL_PASS)
            server.send_message(msg)
        return True
    except Exception as e:
        logging.error(f"Krytyczny błąd wysyłki SMTP: {e}")
        return False

def check_emails():
    """Funkcja łącząca się z IMAP, pobierająca nową pocztę i zlecająca AI odpowiedź."""
    try:
        mail = imaplib.IMAP4_SSL(IMAP_SERVER)
        mail.login(EMAIL_USER, EMAIL_PASS)
        mail.select("inbox")

        # Wyszukaj tylko nieprzeczytane maile
        status, messages = mail.search(None, 'UNSEEN')
        if status != 'OK' or not messages[0]:
            mail.logout()
            return

        for num in messages[0].split():
            status, data = mail.fetch(num, '(RFC822)')
            msg = email.message_from_bytes(data[0][1])
            
            # Dekodowanie tematu
            subject, encoding = decode_header(msg["Subject"])[0]
            if isinstance(subject, bytes): 
                subject = subject.decode(encoding if encoding else 'utf-8', errors='ignore')
            
            # Pobranie adresu nadawcy
            from_email = email.utils.parseaddr(msg["From"])[1]
            
            # Ekstrakcja treści e-maila
            body = ""
            if msg.is_multipart():
                for part in msg.walk():
                    content_type = part.get_content_type()
                    content_disposition = str(part.get("Content-Disposition"))
                    
                    if content_type == "text/plain" and "attachment" not in content_disposition:
                        body = part.get_payload(decode=True).decode(errors='ignore')
                        break
            else:
                body = msg.get_payload(decode=True).decode(errors='ignore')

            # Zabezpieczenie przed nieskończonymi pętlami (autorespondery itp.)
            if from_email.lower() == EMAIL_USER.lower() or "mailer-daemon" in from_email.lower():
                continue

            logging.info(f"Otrzymano nową wiadomość od: {from_email}")
            report_to_discord("📩", "Zapytanie do Zarządu", f"**Od:** {from_email}\n**Temat:** {subject}")

            # Przekazanie do AI i przetworzenie
            ai_response, stats = ask_ollama(from_email, body)
            
            if ai_response:
                # Próba wysłania maila zwrotnego
                if send_reply(from_email, subject, ai_response):
                    # Sukces - Usunięto problematyczne znaki markdown z f-stringa!
                    report_to_discord("💼", "Odpowiedź CEO wysłana pomyślnie", 
                                      f"**Do:** {from_email}\n**Treść:**\n> {ai_response[:800]}...", 
                                      stats=stats)
                else:
                    # Błąd wysyłki - odznaczamy wiadomość, żeby AI spróbowało znowu
                    report_to_discord("❌", "Błąd wysyłki SMTP", f"Serwer SMTP odrzucił wiadomość do {from_email}")
                    mail.store(num, '-FLAGS', '\\Seen') 
            else:
                # Błąd AI - odznaczamy wiadomość
                mail.store(num, '-FLAGS', '\\Seen')
                report_to_discord("⚠️", "Przeciążenie Systemu AI", f"Model nie wygenerował odpowiedzi na zapytanie od {from_email}. Zapytanie zostanie ponowione.")

        mail.logout()
    except Exception as e:
        logging.error(f"Błąd serwera pocztowego (IMAP): {e}")
        report_to_discord("⚠️", "Błąd Połączenia z Pocztą", str(e))

def run_agent():
    """Główna pętla agenta."""
    logging.info("--- AGENT AI CEO START (Hostinger + Ollama + Discord Stats) ---")
    report_to_discord("🚀", "System Operacyjny CEO", "Agent AI został uruchomiony i aktywnie monitoruje skrzynkę firmową.")
    
    while True:
        try:
            check_emails()
            time.sleep(INTERVAL)
        except KeyboardInterrupt:
            logging.info("Zatrzymano Agenta przez użytkownika.")
            report_to_discord("🛑", "Zatrzymanie Systemu", "Agent AI został manualnie wyłączony.")
            break
        except Exception as e:
            logging.error(f"Krytyczny błąd pętli głównej: {e}")
            time.sleep(10)

if __name__ == "__main__":
    run_agent()
