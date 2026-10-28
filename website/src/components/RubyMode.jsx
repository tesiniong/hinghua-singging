import './RubyMode.css';
import DraftMark from './DraftMark';

// 純羅馬字的節，網站資料省略了 tokens（scripts/build/bible_data.py 的 compact_rom_only），
// 這裡照 tokenize_rom 的規則補回：空白與標點斷詞、標點不保留，連字號留在詞內。
const ROM_SPLIT = /[\s.,;:!?'"()[\]…—\u201C\u201D\u2018\u2019]+/;
const romOnlyTokens = (rom) =>
  (rom || '').split(ROM_SPLIT).filter(Boolean).map(w => ({ type: 'word', han: '', rom: w }));
const verseTokens = (verse) => verse.tokens ?? romOnlyTokens(verse.rom);

function RubyMode({ chapter, pageOcrResults, bookName, isForeword }) {
  if (!chapter || !chapter.sections) {
    return <div>沒有經文資料</div>;
  }

  // 過濾出經節（排除段落標題）
  const verses = chapter.sections.filter(section => section.type === 'verse');

  const getPageForVerse = (verseNum) => {
    // 序言不顯示節級頁碼連結
    if (isForeword) return null;
    if (!pageOcrResults) return null;

    // 找到該書該章該節對應的頁面
    // 邏輯：找到最後一個 (chapter:verse) <= (目標chapter:目標verse) 的頁面
    let targetPage = null;
    const sortedPages = Object.keys(pageOcrResults).sort();

    for (const pageNum of sortedPages) {
      const pageInfo = pageOcrResults[pageNum];

      // 檢查書名是否匹配
      if (pageInfo.book_han !== bookName) {
        continue;
      }

      const pageChapter = pageInfo.chapter;
      const pageVerse = pageInfo.verse || 1;

      // 比較頁面起始位置和目標位置
      // 如果頁面起始 <= 目標，則這可能是正確的頁面
      if (pageChapter < chapter.chapter ||
          (pageChapter === chapter.chapter && pageVerse <= verseNum)) {
        targetPage = pageNum;
      } else {
        // 頁面起始 > 目標，表示已經超過了，停止搜尋
        break;
      }
    }

    return targetPage;
  };

  const renderRubyTokens = (tokens, verseHan) => {
    // 找出漢字文本中所有換行符的位置，並轉換為"不含換行符"時的位置
    const adjustedBreakPositions = [];
    if (verseHan) {
      let charCount = 0; // 不含換行符的字符數

      for (let i = 0; i < verseHan.length; i++) {
        if (verseHan[i] === '\n') {
          // 記錄這個換行符應該在第幾個字符之後插入
          adjustedBreakPositions.push(charCount);
        } else {
          charCount++;
        }
      }
    }


    const hasLineBreaks = adjustedBreakPositions.length > 0;

    // 檢查 token 是否為「只有羅馬字」
    const isRomOnly = (token) => {
      if (!token.rom) return false;
      if (!token.han) return true; // 沒有漢字
      // 漢字等同羅馬字（用於不確定漢字時）
      return token.han.normalize('NFC') === token.rom.normalize('NFC');
    };

    // 渲染基本邏輯
    const renderBasicTokens = () => {
      const result = [];

      tokens.forEach((token, idx) => {
        // 在非標點 token 前，檢查是否需要加空格
        // 規則：連續兩個「只有羅馬字」的 token 之間加空格
        if (token.type !== 'punct' && idx > 0) {
          const prevToken = tokens[idx - 1];
          if (isRomOnly(prevToken) && isRomOnly(token)) {
            result.push(<span key={`space-${idx}`}> </span>);
          }
        }

        if (token.type === 'punct') {
          result.push(<span key={idx} className="ruby-punct">{token.han}</span>);
          return;
        }

        // 修正：使用 NFC 正規化來比較字串
        if (token.han && token.rom && token.han.normalize('NFC') === token.rom.normalize('NFC')) {
          result.push(<span key={idx} className="ruby-identical">{token.han}</span>);
          return;
        }

        if (token.han && token.rom) {
          result.push(
            <ruby key={idx} className="ruby-word">
              {token.han}
              <rt><span>{token.rom}</span></rt>
            </ruby>
          );
          return;
        }

        if (token.han && !token.rom) {
          result.push(<span key={idx} className="ruby-word-no-rom">{token.han}</span>);
          return;
        }

        if (token.rom && !token.han) {
          result.push(<span key={idx} className="ruby-rom-only"><span>{token.rom}</span></span>);
          return;
        }
      });

      return result;
    };

    // 如果沒有換行符，直接渲染
    if (!hasLineBreaks) {
      return renderBasicTokens();
    }

    // 有換行符的情況：需要在適當位置插入 <br>
    const result = [];
    let charPosition = 0; // 當前已渲染的字符數（不含換行符）
    let nextBreakIndex = 0; // 下一個需要插入的換行符索引

    tokens.forEach((token, idx) => {
      // 在渲染當前 token 之前，檢查是否需要插入換行符
      while (nextBreakIndex < adjustedBreakPositions.length &&
             charPosition >= adjustedBreakPositions[nextBreakIndex]) {
        result.push(<br key={`br-${nextBreakIndex}`} />);
        nextBreakIndex++;
      }

      // 在非標點 token 前，檢查是否需要加空格
      if (token.type !== 'punct' && idx > 0) {
        const prevToken = tokens[idx - 1];
        if (isRomOnly(prevToken) && isRomOnly(token)) {
          result.push(<span key={`space-${idx}`}> </span>);
        }
      }

      // 渲染當前 token
      if (token.type === 'punct') {
        result.push(<span key={idx} className="ruby-punct">{token.han}</span>);
        if (token.han) charPosition += token.han.length;
      } else if (token.han && token.rom && token.han.normalize('NFC') === token.rom.normalize('NFC')) {
        result.push(<span key={idx} className="ruby-identical">{token.han}</span>);
        charPosition += token.han.length;
      } else if (token.han && token.rom) {
        result.push(
          <ruby key={idx} className="ruby-word">
            {token.han}
            <rt><span>{token.rom}</span></rt>
          </ruby>
        );
        charPosition += token.han.length;
      } else if (token.han && !token.rom) {
        result.push(<span key={idx} className="ruby-word-no-rom">{token.han}</span>);
        charPosition += token.han.length;
      } else if (token.rom && !token.han) {
        result.push(<span key={idx} className="ruby-rom-only"><span>{token.rom}</span></span>);
        // 只有羅馬字沒有漢字，不增加 charPosition
      }
    });

    // 檢查渲染完所有 tokens 後是否還有未處理的換行符
    while (nextBreakIndex < adjustedBreakPositions.length) {
      result.push(<br key={`br-${nextBreakIndex}`} />);
      nextBreakIndex++;
    }

    // 多行經文結尾額外加一個換行
    if (hasLineBreaks) {
      result.push(<br key="final-break" />);
    }

    return result;
  };

  const renderVerse = (verse) => {
    return (
      <>
        {!isForeword && (
          <sup className="verse-marker">
            {verse.verse}
            {getPageForVerse(verse.verse) && (
              <a
                href={`${import.meta.env.BASE_URL}viewer.html?page=${getPageForVerse(verse.verse)}`}
                target="_blank"
                rel="noopener noreferrer"
                className="verse-image-link-ruby"
                title="查看原始掃描頁面"
              >
                📖
              </a>
            )}
            <DraftMark flags={verse.rom_draft} compact />
          </sup>
        )}
        {verse.rom_draft
          ? <span className="rom-draft">{renderRubyTokens(verseTokens(verse), verse.han)}</span>
          : renderRubyTokens(verseTokens(verse), verse.han)}
      </>
    );
  }

  return (
    <div className="ruby-mode">
      <div className="ruby-chapter">
        {verses.map((verse) => (
          isForeword ? (
            <p key={verse.verse} className="ruby-paragraph">
              {renderVerse(verse)}
            </p>
          ) : (
            <span key={verse.verse} className="ruby-verse">
              {renderVerse(verse)}
            </span>
          )
        ))}
      </div>
    </div>
  );
}

export default RubyMode;
