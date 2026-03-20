from llama_index.core import Settings, SimpleDirectoryReader, VectorStoreIndex
from llama_index.embeddings.openai import OpenAIEmbedding
from dotenv import load_dotenv
load_dotenv()  # 自动寻找并加载 .env 文件中的变量

def main() -> None:
    # Vectorization only: OpenAI embeddings (cheaper & strong).
    Settings.embed_model = OpenAIEmbedding(model="text-embedding-3-small")

    docs = SimpleDirectoryReader("docs").load_data()
    index = VectorStoreIndex.from_documents(docs)
    index.storage_context.persist("./storage")


if __name__ == "__main__":
    main()
