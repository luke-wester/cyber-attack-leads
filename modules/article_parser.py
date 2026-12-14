from newspaper import Article, Config
from openai import OpenAI
from config import OPENAI_API_KEY, OPENAI_MODEL

_client = None


def client():
    global _client
    if _client is None:
        _client = OpenAI(api_key=OPENAI_API_KEY, timeout=20)
    return _client


def ask(prompt, max_tokens):
    response = client().chat.completions.create(
        model=OPENAI_MODEL,
        messages=[{"role": "user", "content": prompt}],
        max_completion_tokens=max_tokens,
    )
    return (response.choices[0].message.content or "").strip()


def article_config():
    config = Config()
    config.browser_user_agent = "CyberAttackLeads/1.0"
    config.request_timeout = 12
    return config


def clean_company_name(company):
    if not company:
        return None
    cleaned = company.strip().splitlines()[0].strip(' \"\'.:;,-')
    prefixes = [
        "the affected company is ",
        "the impacted company is ",
        "affected company: ",
        "impacted company: ",
        "company: ",
    ]
    lowered = cleaned.lower()
    for prefix in prefixes:
        if lowered.startswith(prefix):
            cleaned = cleaned[len(prefix):].strip(' \"\'.:;,-')
            break
    return cleaned or None


def extract_company_from_article(url):
    article = Article(url, config=article_config())
    try:
        article.download()
        article.parse()
    except Exception as e:
        print(f"Download error for {url}: {e}")
        return None, None
    if not article.text:
        return None, None
    return clean_company_name(ask_gpt_for_company(article.text)), article.text


def ask_gpt_for_company(content):
    prompt = (
        "Extract the name of the company affected by the breach in this article. "
        "Return only the company name:\n"
        f"{content[:3000]}"
    )
    try:
        text = ask(prompt, 50)
        return text
    except Exception as e:
        print(f"OpenAI company extraction error: {e}")
        return None


def summarize_breach(content):
    prompt = (
        "Summarize the following breach in one concise sentence for a sales rep to understand what happened:\n"
        f"{content[:5000]}"
    )
    try:
        text = ask(prompt, 80)
        return text
    except Exception as e:
        print(f"OpenAI summary error: {e}")
        return "Summary not available"


def score_breach_severity(summary):
    prompt = (
        "Score this breach summary from 1 to 100 based on how serious the breach sounds. "
        "Return only the number:\n"
        f"{summary}"
    )
    try:
        text = ask(prompt, 10)
        digits = ''.join(filter(str.isdigit, text))
        score = int(digits) if digits else 50
        return max(1, min(score, 100))
    except Exception as e:
        print(f"OpenAI severity score error: {e}")
        return 50


def generate_email_draft(name, title, company, breach_summary, source, date):
    prompt = (
        f"Write a short, professional cold outreach email to {name}, a {title} at {company}. "
        f"The company recently had a breach reported by {source} on {date} with the following summary:\n"
        f"\"{breach_summary}\"\n\n"
        "The tone should be helpful, concise, and friendly. Include a clear reason for reaching out and an invitation to connect. "
        "End with the sender offering value, not a sales pitch. No more than 4 sentences."
    )
    try:
        text = ask(prompt, 200)
        return text
    except Exception as e:
        print(f"OpenAI email draft error: {e}")
        return "Email draft unavailable."
