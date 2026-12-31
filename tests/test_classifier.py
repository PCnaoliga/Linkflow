import pytest

from app.services.classifier import classify_link


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/docs/repo", "tecnico"),
        ("https://www.programmingfonts.org/#bigblue-terminal", "tecnico"),
        ("https://empresa.gupy.io/jobs/123", "vaga"),
        ("https://www.linkedin.com/jobs/view/123?x=1", "vaga"),
        ("https://www.linkedin.com/jobs", "vaga"),
        ("https://www.linkedin.com/jobsomething", "outro"),
        ("https://www.goodreads.com/book/show/1", "livro"),
        ("https://www.skoob.com.br/livro/1", "livro"),
        ("https://www.amazon.com.br/livros/livro", "livro"),
        ("https://www.amazon.co.uk/dp/book", "livro"),
        ("https://www.amazon.com.br/livros/programa%C3%A7%C3%A3o/livro", "tecnico"),
        ("https://www.goodreads.com/shelf/show/programming", "tecnico"),
        ("https://www.amazon.com.evil.example/books", "outro"),
        ("https://zerouni.study/", "tecnico"),
        ("https://universidade.edu.br/material", "tecnico"),
        ("https://arxiv.org/abs/1234.56789", "tecnico"),
        ("https://docs.example.org/reference", "tecnico"),
        ("https://developer.example.org/reference", "tecnico"),
        ("https://coursera.org/learn/study", "tecnico"),
        ("https://somestudy.example/learn", "outro"),
        ("https://jobs.lever.co/acme", "vaga"),
        ("https://apply.workable.com/acme", "vaga"),
        ("https://carreiras.solides.com.br/", "vaga"),
        ("https://org.inhire.app/job", "vaga"),
        ("https://www.catho.com.br/", "vaga"),
        ("https://www.glassdoor.com.br/vaga", "vaga"),
        ("https://www.glassdoor.com.br.evil.example/vaga", "outro"),
        ("https://unrelated.example/careers/engineer", "vaga"),
        ("https://author.substack.com/p/article", "outro"),
        ("https://youtu.be/test", "outro"),
        ("https://manyarchives.org/", "outro"),
        ("https://unrelated.example/jobs", "outro"),
        ("https://github.com.attacker.example/repo", "outro"),
        ("https://notgithub.com/repo", "outro"),
        ("http://[2001:db8::1]/github.com", "outro"),
    ],
)
def test_classifies_url_without_using_network(url, expected):
    assert classify_link(url) == expected
